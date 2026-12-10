"""주체 적재기: 표 → 묶음, 묶음 → RDF가 SHACL을 통과, 위반 노드는 (종류, 키)로 돌아와 빠진다."""

from datetime import date

import pyarrow as pa
import pytest

from aml_kg.graph import entities, loader, store
from aml_kg.graph.batches import make_batches
from aml_kg.graph.ontology import validate
from aml_kg.graph.rdf import Batch, entity_graph, key_of, node
from aml_kg.kyc.schema import ACCOUNTS, CUSTOMERS, PERSONS, SYSTEM_ENTITIES


def tables(orphan: bool = False) -> dict[str, pa.Table]:
    """주체 3(법인 C1 계좌 2, 개인 C2 계좌 1, 특수주체 S1 계좌 1). orphan이면 C2 고객 행을 뺀다."""
    accounts = [
        ("010:A1", "010", "A1", "Bank A", "C1", "corporation", "Corporation #1"),
        ("021:A2", "021", "A2", "Bank B", "C1", "corporation", "Corporation #1"),
        ("010:A3", "010", "A3", "Bank A", "C2", "individual", "Individual #2"),
        ("010:S1", "010", "S1", "Bank A", "S1", "country", "Country #1"),
    ]
    customers = [("C1", "corporation", "합성상사", None, "KR")]
    if not orphan:
        customers.append(("C2", "individual", "홍길동(합성)", date(1980, 1, 1), "KR"))
    persons = [("P-C1", "김대표(합성)", date(1970, 5, 5), "KR", "C1")]
    systems = [("S1", "country", "Country #1")]
    rows = lambda schema, data: pa.Table.from_pylist(  # noqa: E731
        [dict(zip(schema.names, r, strict=True)) for r in data], schema
    )
    return {
        "accounts": rows(ACCOUNTS, accounts),
        "kyc_customers": rows(CUSTOMERS, customers),
        "kyc_persons": rows(PERSONS, persons),
        "kyc_system_entities": rows(SYSTEM_ENTITIES, systems),
    }


def test_batches_group_by_entity_and_carry_banks() -> None:
    batches = make_batches(tables(), size=2)
    assert [b.index for b in batches] == [0, 1]
    first, second = batches
    assert [c["entity_id"] for c in first.customers] == ["C1", "C2"]  # entity_id 정렬
    assert first.customers[0]["accounts"] == ["010:A1", "021:A2"]
    assert [p["person_id"] for p in first.persons] == ["P-C1"]
    assert {b["code"] for b in first.banks} == {"010", "021"}
    assert second.systems[0]["entity_id"] == "S1" and second.accounts[0]["owner_kind"] == "system"
    assert len(make_batches(tables(), size=2, limit=1)[0].accounts) == 2


def test_batch_graph_passes_shacl() -> None:
    (batch,) = make_batches(tables(), size=10)
    assert validate(entity_graph(batch)) == []


def test_orphan_account_hits_rule_8_and_is_skipped() -> None:
    (batch,) = make_batches(tables(orphan=True), size=10)
    found = entities.validate_batch(batch)
    assert {e["rule"] for e in found} == {8}
    assert {key_of(e["node"]) for e in found} == {("account", "010:A3")}
    assert key_of(str(node("customer", "C1"))) == ("customer", "C1")


def test_expected_subtracts_violating_nodes() -> None:
    batches = make_batches(tables(), size=10)
    errors = pa.Table.from_pylist(
        [{"stage": "entities", "batch": 0, "node": str(node("account", "010:A3")), "message": "x"}],
        loader.ERRORS,
    )
    want = entities.expected(batches, errors)
    assert want["Account"] == 3 and want["AT"] == 3 and want["Bank"] == 2
    assert want["Customer"] == 2 and want["OWNS"] == 3 and want["REPRESENTS"] == 1


@pytest.mark.integration
def test_write_skips_violations_and_is_idempotent() -> None:
    """graph 프로필의 Neo4j에 작은 묶음을 두 번 쓰고 수가 같은지. 테스트 노드는 끝에 지운다."""
    driver = store.connect()
    (batch,) = make_batches(tables(orphan=True), size=10)
    batch = Batch(batch.index, batch.banks, batch.accounts, batch.customers, [], [])
    for rows, key in ((batch.banks, "code"), (batch.accounts, "account_id")):
        for r in rows:
            r[key] = "T-" + r[key]
    for a in batch.accounts:
        a["bank"] = "T-" + a["bank"]
    for c in batch.customers:
        c["entity_id"] = "T-" + c["entity_id"]
        c["accounts"] = ["T-" + x for x in c["accounts"]]
    try:
        store.ensure_constraints(driver)
        for _ in range(2):
            written = store.write(driver, batch, {("account", "T-010:A3")})
        assert written == {"bank": 2, "account": 3, "customer": 1, "system": 0, "person": 0}
        n, _, _ = driver.execute_query(
            "MATCH (a:Account) WHERE a.id STARTS WITH 'T-' RETURN count(a) AS n"
        )
        assert n[0]["n"] == 3
    finally:
        driver.execute_query(
            "MATCH (n) WHERE n.id STARTS WITH 'T-' OR n.code STARTS WITH 'T-' DETACH DELETE n"
        )
        driver.close()
