"""적재 공통 루프(architecture 4단계): 묶음 → SHACL 검사(프로세스 병렬) → Neo4j MERGE → 끝 검증.

주체(entities)와 거래(transactions) 두 단계가 같은 루프를 쓴다. 단계마다 다른 것은 Stage에 담는다.
위반 노드는 Neo4j에 넣지 않고 묶음별 parquet(data/graph_errors/<단계>-NNNNN.parquet)에 모아
끝에 aml.graph_errors의 그 단계 행만 덮어쓴다. 체크포인트는 마지막으로 끝난 묶음 번호
(data/graph-<단계>.state).
"""

import warnings
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from neo4j import Driver

from aml_kg import lake
from aml_kg.graph import store
from aml_kg.graph.rdf import key_of
from aml_kg.kyc.schema import NAMESPACE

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


@dataclass(frozen=True)
class Stage:
    """name: 'entities' | 'transactions'. validate는 워커에서 돌므로 모듈 수준 함수여야 한다."""

    name: str
    validate: Callable[[object], list[dict]]  # 묶음 → 위반 행(ERRORS 스키마)
    write: Callable[[Driver, object, set], dict[str, int]]  # 위반 노드를 빼고 MERGE
    setup: Callable[[Driver], tuple] | None = None  # 워커 초기화 인자(거래: 적재된 계좌 id)
    initializer: Callable | None = None

    @property
    def state(self) -> Path:
        return Path(f"data/graph-{self.name}.state")

    def error_files(self) -> list[Path]:
        return sorted(ERRORS_DIR.glob(f"{self.name}-*.parquet")) if ERRORS_DIR.exists() else []


@dataclass
class Result:
    batches: int
    written: Counter  # 종류별 쓴 행 수(이번 실행)
    errors: int


def run(stage: Stage, batches: list, resume: bool, workers: int, on_batch=lambda b, n: None):
    start = int(stage.state.read_text()) + 1 if resume and stage.state.exists() else 0
    if start == 0:
        for f in stage.error_files():
            f.unlink()
    ERRORS_DIR.mkdir(parents=True, exist_ok=True)
    todo = batches[start:]
    written, errors = Counter(), 0
    driver = store.connect()
    store.ensure_constraints(driver)
    initargs = stage.setup(driver) if stage.setup else ()
    with ProcessPoolExecutor(workers, initializer=stage.initializer, initargs=initargs) as pool:
        for batch, found in zip(todo, pool.map(stage.validate, todo), strict=True):
            skip = {key_of(e["node"]) for e in found}
            written.update(stage.write(driver, batch, skip))
            if found:
                table = pa.Table.from_pylist(found, ERRORS)
                pq.write_table(table, ERRORS_DIR / f"{stage.name}-{batch.index:05}.parquet")
            errors += len(found)
            stage.state.write_text(str(batch.index))
            on_batch(batch, len(found))
    driver.close()
    return Result(len(todo), written, errors)


def errors(stage: Stage) -> pa.Table:
    files = stage.error_files()
    return pa.concat_tables([pq.read_table(f) for f in files]) if files else ERRORS.empty_table()


def publish_errors(stage: Stage) -> str:
    """aml.graph_errors에서 이 단계 행만 이번 결과로 바꾼다(다른 단계 행은 그대로)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 위반 0건이면 pyiceberg가 "지울 행 없음" 경고를 낸다
        cat = lake.catalog()
        where = f"stage = '{stage.name}'"
        return lake.overwrite(cat, NAMESPACE, "graph_errors", errors(stage), where)


def bad_nodes(errors: pa.Table) -> Counter:
    """위반 노드를 종류별로 센다(같은 노드의 위반 여러 건은 하나)."""
    return Counter(key_of(n)[0] for n in set(errors["node"].to_pylist()))
