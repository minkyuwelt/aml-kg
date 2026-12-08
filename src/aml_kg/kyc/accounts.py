"""accounts CSV → aml.accounts 표. 은행 코드는 거래 쪽 형식("0" + Bank ID)으로 맞춘다.

규칙 근거: 거래의 (은행, 계좌) 515,088개가 이 변환으로 전부 accounts와 이어졌다
(docs/runs/2026-12-08-accounts-join-mac.md).
"""

from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from aml_kg.kyc.schema import ACCOUNTS, ACCOUNTS_HEADER, ENTITY_KINDS


def to_tx_bank(bank_id: str) -> str:
    return "0" + bank_id


def entity_kind(entity_name: str) -> str:
    """'Sole Proprietorship #50438' → 'sole_proprietorship'. 모르는 유형은 ValueError."""
    head = entity_name.rsplit(" #", 1)[0]
    try:
        return ENTITY_KINDS[head]
    except KeyError as e:
        raise ValueError(f"모르는 Entity 유형: {entity_name!r}") from e


def read_accounts(path: Path, limit: int | None = None) -> pa.Table:
    raw = pacsv.read_csv(
        path,
        read_options=pacsv.ReadOptions(column_names=ACCOUNTS_HEADER, skip_rows=1),
        convert_options=pacsv.ConvertOptions(
            column_types=dict.fromkeys(ACCOUNTS_HEADER, pa.string())
        ),
    )
    if limit:
        raw = raw.slice(0, limit)
    bank = pc.binary_join_element_wise("0", raw["Bank ID"], "")
    kinds = pa.array([entity_kind(n) for n in raw["Entity Name"].to_pylist()], pa.string())
    return pa.table(
        {
            "account_id": pc.binary_join_element_wise(bank, raw["Account Number"], ":"),
            "bank": bank,
            "number": raw["Account Number"],
            "bank_name": raw["Bank Name"],
            "entity_id": raw["Entity ID"],
            "entity_kind": kinds,
            "entity_name": raw["Entity Name"],
        },
        schema=ACCOUNTS,
    )
