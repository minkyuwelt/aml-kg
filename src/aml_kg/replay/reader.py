"""거래 CSV 한 줄 → tx.raw 메시지(11필드, docs/architecture.md 5.1).

세탁 라벨(Is Laundering)은 이 모듈 밖으로 나가지 않는다(ADR 0006).
금액은 CSV 문자열 그대로 둔다. float는 센트 오차가 생기고, Flink는 문자열도 DECIMAL로 읽는다.
"""

import csv
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

HEADER = [
    "Timestamp",
    "From Bank",
    "Account",
    "To Bank",
    "Account",
    "Amount Received",
    "Receiving Currency",
    "Amount Paid",
    "Payment Currency",
    "Payment Format",
    "Is Laundering",
]


def to_tx(row_no: int, row: list[str]) -> dict:
    """CSV 행 하나를 계약 메시지로. row_no(1부터, 머리글 제외)가 tx_id."""
    (
        ts,
        from_bank,
        from_acct,
        to_bank,
        to_acct,
        amt_recv,
        cur_recv,
        amt_paid,
        cur_paid,
        channel,
        _,
    ) = row
    return {
        "tx_id": row_no,
        "ts": datetime.strptime(ts, "%Y/%m/%d %H:%M").isoformat(),
        "from_bank": from_bank,
        "from_account": from_acct,
        "to_bank": to_bank,
        "to_account": to_acct,
        "amount_paid": amt_paid,
        "currency_paid": cur_paid,
        "amount_received": amt_recv,
        "currency_received": cur_recv,
        "channel": channel,
    }


def read_tx(path: Path, start: int = 1, limit: int = 0) -> Iterator[dict]:
    """start번 행부터 limit건(0이면 끝까지) 계약 메시지를 낸다. 머리글이 다르면 바로 멈춘다."""
    with path.open(newline="") as f:
        rows = csv.reader(f)
        header = next(rows)
        if header != HEADER:
            raise ValueError(f"머리글이 IBM HI-Small 형식과 다름: {header}")
        for row_no, row in enumerate(rows, start=1):
            if row_no < start:
                continue
            if limit and row_no >= start + limit:
                break
            yield to_tx(row_no, row)
