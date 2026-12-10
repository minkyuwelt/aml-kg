"""주체 적재(architecture 4단계 앞부분): 창고 → 묶음 → SHACL 검사(병렬) → Neo4j MERGE.

묶음 검사는 서로 독립이라 프로세스 풀로 나눠 돌리고, Neo4j 쓰기는 본 프로세스가 순서대로 한다.
위반 노드는 Neo4j에 넣지 않고 묶음별 parquet(data/graph_errors/)에 모아 끝에 aml.graph_errors로.
체크포인트는 마지막으로 끝난 묶음 번호(data/graph-entities.state).
"""

import shutil
import warnings
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from aml_kg import lake
from aml_kg.graph import store
from aml_kg.graph.batches import make_batches, read_tables
from aml_kg.graph.ontology import load, validate
from aml_kg.graph.rdf import Batch, entity_graph, key_of
from aml_kg.kyc.schema import NAMESPACE

STATE = Path("data/graph-entities.state")
ERRORS_DIR = Path("data/graph_errors")
ERRORS = pa.schema(
    [
        pa.field("stage", pa.string(), nullable=False),
        pa.field("batch", pa.int32(), nullable=False),
        pa.field("node", pa.string(), nullable=False),
        pa.field("rule", pa.int32()),
        pa.field("path", pa.string()),
        pa.field("message", pa.string(), nullable=False),
    ]
)
_shapes = None


def validate_batch(batch: Batch) -> list[dict]:
    """워커에서 돈다. 모양 그래프는 프로세스마다 한 번만 읽는다."""
    global _shapes
    _shapes = _shapes or load("shapes")
    return [
        {
            "stage": "entities",
            "batch": batch.index,
            "node": v.node,
            "rule": v.rule,
            "path": v.path,
            "message": v.message,
        }
        for v in validate(entity_graph(batch), _shapes)
    ]


@dataclass
class Result:
    batches: int
    written: Counter  # 종류별 쓴 행 수(이번 실행)
    errors: int


def plan(limit: int = 0, size: int = 5000) -> list[Batch]:
    return make_batches(read_tables(), size, limit)


def run(batches: list[Batch], resume: bool, workers: int, on_batch=lambda b, n: None) -> Result:
    start = int(STATE.read_text()) + 1 if resume and STATE.exists() else 0
    if start == 0 and ERRORS_DIR.exists():
        shutil.rmtree(ERRORS_DIR)
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)
    todo = batches[start:]
    written, errors = Counter(), 0
    driver = store.connect()
    store.ensure_constraints(driver)
    with ProcessPoolExecutor(workers) as pool:
        for batch, found in zip(todo, pool.map(validate_batch, todo), strict=True):
            skip = {key_of(e["node"]) for e in found}
            written.update(store.write(driver, batch, skip))
            if found:
                pq.write_table(
                    pa.Table.from_pylist(found, ERRORS),
                    ERRORS_DIR / f"entities-{batch.index:05}.parquet",
                )
            errors += len(found)
            STATE.write_text(str(batch.index))
            on_batch(batch, len(found))
    driver.close()
    return Result(len(todo), written, errors)


def all_errors() -> pa.Table:
    files = sorted(ERRORS_DIR.glob("entities-*.parquet")) if ERRORS_DIR.exists() else []
    return pa.concat_tables([pq.read_table(f) for f in files]) if files else ERRORS.empty_table()


def publish_errors() -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 위반 0건이면 pyiceberg가 "지울 행 없음" 경고를 낸다
        return lake.overwrite(lake.catalog(), NAMESPACE, "graph_errors", all_errors())


def expected(batches: list[Batch], errors: pa.Table) -> dict[str, int]:
    """입력 − 위반 노드 = Neo4j에 있어야 하는 수. 라벨·관계 이름은 Neo4j 쪽."""
    total = Counter(Bank=len({bank["code"] for b in batches for bank in b.banks}))
    for b in batches:
        total.update(
            Account=len(b.accounts),
            Customer=len(b.customers),
            Person=len(b.persons),
            SystemEntity=len(b.systems),
            AT=len(b.accounts),
            OWNS=sum(len(c["accounts"]) for c in b.customers),
            REPRESENTS=len(b.persons),
        )
    bad = Counter(key_of(n)[0] for n in set(errors["node"].to_pylist()))
    label = {"bank": "Bank", "account": "Account", "customer": "Customer", "person": "Person"}
    label["system"] = "SystemEntity"
    for kind, n in bad.items():
        total[label[kind]] -= n
    total["AT"] = total["Account"]
    return dict(total)
