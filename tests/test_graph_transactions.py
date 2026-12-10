"""거래 적재기: 거래 모양만 뽑아도 sh:in이 살고, 없는 계좌·틀린 채널은 규칙 9, 쓰기는 멱등."""

from datetime import datetime
from decimal import Decimal

import pyarrow as pa
import pytest

from aml_kg.graph import loader, store, transactions
from aml_kg.graph.ontology import AML, shapes_for, validate
from aml_kg.graph.rdf import key_of, node, tx_graph
from aml_kg.graph.transactions import TxBatch

ACCOUNTS = {"010:A1", "021:A2"}


def tx(tx_id: int, to_id: str = "021:A2", channel: str = "Credit Card") -> dict:
    return {
        "tx_id": tx_id,
        "ts": datetime(2022, 9, 1, 0, 20),
        "from_id": "010:A1",
        "to_id": to_id,
        "amount_paid": Decimal("100.00"),
        "currency_paid": "US Dollar",
        "amount_received": Decimal("100.00"),
        "currency_received": "US Dollar",
        "channel": channel,
    }


def test_transaction_shapes_only_and_valid_batch_passes() -> None:
    shapes = shapes_for(AML.Transaction)
    assert len(list(shapes.subjects(predicate=None, object=None))) > 0
    assert validate(tx_graph([tx(1), tx(2)], ACCOUNTS), shapes) == []


def test_unknown_account_and_bad_channel_hit_rule_9() -> None:
    transactions.init_worker(ACCOUNTS)
    found = transactions.validate_batch(TxBatch(0, [tx(1, to_id="099:X"), tx(2, channel="Hawala")]))
    assert {e["rule"] for e in found} == {9}
    assert {key_of(e["node"]) for e in found} == {("tx", "1"), ("tx", "2")}
    assert {e["stage"] for e in found} == {"transactions"}


def test_bank_code_leading_zeros_are_stripped() -> None:
    row = transactions._with_ids(
        {"from_bank": "010", "from_account": "A1", "to_bank": "0021", "to_account": "A2"}
    )
    assert (row["from_id"], row["to_id"]) == ("10:A1", "21:A2")


def test_expected_subtracts_violating_transactions() -> None:
    batches = [TxBatch(0, [tx(1), tx(2), tx(3), tx(3)])]  # 3이 두 번 와도 SENT는 하나
    errors = pa.Table.from_pylist(
        [{"stage": "transactions", "batch": 0, "node": str(node("tx", "2")), "message": "x"}] * 2,
        loader.ERRORS,
    )
    assert transactions.expected(batches, errors) == {"SENT": 2}


@pytest.mark.integration
def test_write_sent_is_idempotent() -> None:
    driver = store.connect()
    rows = [tx(-1), tx(-2)]
    for r in rows:
        r["from_id"], r["to_id"] = "T-010:A1", "T-021:A2"
    try:
        store.ensure_constraints(driver)
        driver.execute_query("MERGE (:Account {id: 'T-010:A1'}) MERGE (:Account {id: 'T-021:A2'})")
        for _ in range(2):
            written = transactions.write(driver, TxBatch(0, rows), {("tx", "-2")})
        assert written == {"tx": 1}
        n, _, _ = driver.execute_query(
            "MATCH (:Account {id: 'T-010:A1'})-[s:SENT]->() RETURN count(s) AS n, min(s.tx_id) AS t"
        )
        assert (n[0]["n"], n[0]["t"]) == (1, -1)
    finally:
        driver.execute_query("MATCH (n:Account) WHERE n.id STARTS WITH 'T-' DETACH DELETE n")
        driver.close()
