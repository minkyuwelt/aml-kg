"""accounts CSV → aml.accounts 표. 은행 코드의 기준 형식은 accounts의 Bank ID(앞 0 없음).

거래 파일의 은행 코드는 Bank ID 앞에 0이 1개 또는 2개 붙어 은행마다 다르다. 그래서 거래 쪽이
앞 0을 떼고 맞춘다. 숫자로 비교하면 거래 (은행, 계좌) 515,088개가 전부 이어진다
(docs/runs/2026-12-08-accounts-join-mac.md).
"""

from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

from aml_kg.kyc.schema import ACCOUNTS, ACCOUNTS_HEADER, ENTITY_KINDS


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
    bank = raw["Bank ID"]
    if pc.any(pc.starts_with(bank, "0")).as_py():
        raise ValueError("Bank ID에 앞 0이 있다. 계좌 키 규칙(앞 0 없음)을 다시 봐야 한다")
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
