"""주체 적재 단계: 창고 네 표 → 주체 5,000개 묶음(계좌+소유자+은행) → SHACL 전 규칙 → Neo4j."""

from collections import Counter

import pyarrow as pa

from aml_kg.graph import store
from aml_kg.graph.batches import make_batches, read_tables
from aml_kg.graph.loader import Stage, bad_nodes
from aml_kg.graph.ontology import load, validate
from aml_kg.graph.rdf import Batch, entity_graph

_shapes = None


def validate_batch(batch: Batch) -> list[dict]:
    """워커에서 돈다. 모양 그래프는 프로세스마다 한 번만 읽는다."""
    global _shapes
    _shapes = _shapes or load("shapes")
    return [
        {"stage": "entities", "batch": batch.index, "node": v.node, "rule": v.rule}
        | {"path": v.path, "message": v.message}
        for v in validate(entity_graph(batch), _shapes)
    ]


STAGE = Stage("entities", validate_batch, store.write)


def plan(limit: int = 0, size: int = 5000) -> list[Batch]:
    return make_batches(read_tables(), size, limit)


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
    label = {"bank": "Bank", "account": "Account", "customer": "Customer", "person": "Person"}
    label["system"] = "SystemEntity"
    for kind, n in bad_nodes(errors).items():
        total[label[kind]] -= n
    total["AT"] = total["Account"]
    return dict(total)
