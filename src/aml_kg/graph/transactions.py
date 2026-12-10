"""거래 적재 단계: 창고 transactions → 1만 건 묶음 → 거래 규칙(9·11)만 SHACL → (from)-[:SENT]->(to).

from/to 계좌는 Neo4j에 적재된 Account id 집합과 대조한다. 집합에 없으면 RDF에 Account 타입을
붙이지 않아 규칙 9(sh:class aml:Account)에 걸리고, 그 거래는 들어가지 않는다. 주체 적재가 먼저다.
"""

from dataclasses import dataclass

import pyarrow as pa
from neo4j import Driver

from aml_kg import lake
from aml_kg.graph import store
from aml_kg.graph.loader import Stage, bad_nodes
from aml_kg.graph.ontology import AML, shapes_for, validate
from aml_kg.graph.rdf import tx_graph
from aml_kg.kyc.schema import NAMESPACE

COLUMNS = (
    "tx_id", "ts", "from_bank", "from_account", "to_bank", "to_account", "amount_paid",
    "currency_paid", "amount_received", "currency_received", "channel",
)  # fmt: skip


@dataclass
class TxBatch:
    index: int
    rows: list[dict]  # COLUMNS 열의 행 + from_id/to_id('BankID:계좌번호', _with_ids)


_shapes = None
_accounts: set[str] = set()


def init_worker(accounts: set[str]) -> None:
    global _accounts
    _accounts = accounts


def validate_batch(batch: TxBatch) -> list[dict]:
    global _shapes
    _shapes = _shapes or shapes_for(AML.Transaction)
    return [
        {"stage": "transactions", "batch": batch.index, "node": v.node, "rule": v.rule}
        | {"path": v.path, "message": v.message}
        for v in validate(tx_graph(batch.rows, _accounts), _shapes)
    ]


def write(driver: Driver, batch: TxBatch, skip: set[tuple[str, str]]) -> dict[str, int]:
    rows = [r for r in batch.rows if ("tx", str(r["tx_id"])) not in skip]
    if rows:
        driver.execute_query(store.MERGE_SENT, rows=[store.sent_row(r) for r in rows])
    return {"tx": len(rows)}


STAGE = Stage("transactions", validate_batch, write, store.account_ids, init_worker)


def plan(limit: int = 0, size: int = 10000) -> list[TxBatch]:
    """tx_id 순으로 size건씩. 순서가 고정이라 --resume이 같은 묶음에서 이어진다."""
    table = lake.read(NAMESPACE, "transactions", COLUMNS).sort_by("tx_id")
    if limit:
        table = table.slice(0, limit)
    return [
        TxBatch(i, [_with_ids(r) for r in table.slice(start, size).to_pylist()])
        for i, start in enumerate(range(0, table.num_rows, size))
    ]


def _with_ids(row: dict) -> dict:
    """계좌 id는 'BankID:번호'. 거래 은행 코드는 앞 0이 1~2개 붙어 있어 뗀다(architecture 5.2)."""
    row["from_id"] = f"{row['from_bank'].lstrip('0')}:{row['from_account']}"
    row["to_id"] = f"{row['to_bank'].lstrip('0')}:{row['to_account']}"
    return row


def expected(batches: list[TxBatch], errors: pa.Table) -> dict[str, int]:
    """고유 tx_id 수 − 위반 거래 수. 같은 tx_id 행이 여러 번 와도(재생 중복) SENT는 하나다."""
    unique = {r["tx_id"] for b in batches for r in b.rows}
    return {"SENT": len(unique) - bad_nodes(errors)["tx"]}
