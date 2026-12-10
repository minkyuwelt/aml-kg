"""거래 CSV → tx.raw 메시지(11필드, docs/architecture.md 5.1), 시간순.

세탁 라벨(Is Laundering)은 이 모듈 밖으로 나가지 않는다(ADR 0006).
금액은 CSV 문자열 그대로 둔다. float는 센트 오차가 생기고, Flink는 문자열도 DECIMAL로 읽는다.
IBM 파일은 시간순이 아니라(97%가 1시간 이상 늦음, docs/data/ibm-aml-hi-small.md) 전체를 읽어
Timestamp로 안정 정렬한 뒤 낸다. tx_id는 정렬 전 행 번호라 eval.tx_labels와 그대로 이어진다.
"""

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pandas as pd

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


def to_tx(row_no: int, row: tuple[str, ...]) -> dict:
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


def read_sorted(path: Path) -> pd.DataFrame:
    """CSV 전체를 문자열로 읽어 Timestamp 순으로 안정 정렬. index = 원래 행 번호(1부터)."""
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    if list(df.columns) != [*HEADER[:4], "Account.1", *HEADER[5:]]:
        raise ValueError(f"머리글이 IBM HI-Small 형식과 다름: {list(df.columns)}")
    df.index += 1
    # "2022/09/01 00:20" 형식은 글자 순서가 시간 순서. 같은 분 안에서는 파일 순서 유지(stable)
    return df.sort_values("Timestamp", kind="stable")


def read_tx(path: Path, start: int = 1, limit: int = 0) -> Iterator[dict]:
    """시간순 start번째(1부터) 거래부터 limit건(0이면 끝까지) 계약 메시지를 낸다."""
    df = read_sorted(path).iloc[start - 1 : start - 1 + limit if limit else None]
    for row_no, *row in df.itertuples(name=None):
        yield to_tx(row_no, tuple(row))
