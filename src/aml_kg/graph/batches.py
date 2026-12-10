"""창고의 accounts·kyc_* 네 표를 읽어 소유 주체(entity_id) 기준 묶음으로 자른다.

묶음은 entity_id 정렬 순으로 고정되어 같은 입력이면 같은 번호가 나온다(--resume가 번호로 이어간다).
한 묶음에는 그 주체들의 계좌·고객/특수주체·대표자와 계좌가 가리키는 은행이 함께 들어간다.
"""

from collections import defaultdict
from itertools import groupby
from operator import itemgetter

import pyarrow as pa

from aml_kg import lake
from aml_kg.graph.rdf import Batch
from aml_kg.kyc.schema import CUSTOMER_KINDS, NAMESPACE

TABLES = ("accounts", "kyc_customers", "kyc_persons", "kyc_system_entities")
ACCOUNT_COLUMNS = ("account_id", "bank", "number", "bank_name", "entity_id", "entity_kind")


def read_tables() -> dict[str, pa.Table]:
    tables = {name: lake.read(NAMESPACE, name) for name in TABLES}
    tables["accounts"] = tables["accounts"].select(ACCOUNT_COLUMNS)
    return tables


def make_batches(tables: dict[str, pa.Table], size: int, limit: int = 0) -> list[Batch]:
    accounts = sorted(tables["accounts"].to_pylist(), key=itemgetter("entity_id"))
    by_entity = {k: list(v) for k, v in groupby(accounts, key=itemgetter("entity_id"))}
    customers = {r["entity_id"]: r for r in tables["kyc_customers"].to_pylist()}
    systems = {r["entity_id"]: r for r in tables["kyc_system_entities"].to_pylist()}
    persons = defaultdict(list)
    for r in tables["kyc_persons"].to_pylist():
        persons[r["represents"]].append(r)
    entity_ids = sorted(by_entity)
    if limit:
        entity_ids = entity_ids[:limit]
    batches = []
    for i in range(0, len(entity_ids), size):
        b = Batch(index=len(batches))
        for eid in entity_ids[i : i + size]:
            _add_entity(b, eid, by_entity[eid], customers.get(eid), systems.get(eid), persons[eid])
        banks = {
            a["bank"]: a["bank_name"] for eid in entity_ids[i : i + size] for a in by_entity[eid]
        }
        b.banks = [{"code": code, "name": name} for code, name in sorted(banks.items())]
        batches.append(b)
    return batches


def _add_entity(
    b: Batch, eid: str, accounts: list[dict], customer: dict | None, system: dict | None, reps: list
) -> None:
    kind = accounts[0]["entity_kind"]
    owner_kind = "customer" if kind in CUSTOMER_KINDS else "system"
    for a in accounts:
        b.accounts.append(
            {
                "account_id": a["account_id"],
                "bank": a["bank"],
                "number": a["number"],
                "owner_kind": owner_kind,
            }
        )
    # 고객·특수주체 행이 없으면 그대로 둔다. 계좌의 규칙 8(소유자 정확히 1)이 위반으로 잡아낸다.
    if customer:
        b.customers.append({**customer, "accounts": [a["account_id"] for a in accounts]})
        b.persons.extend(reps)
    if system:
        b.systems.append(system)
