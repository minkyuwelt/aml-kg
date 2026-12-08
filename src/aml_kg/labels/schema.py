"""eval 네임스페이스 테이블 모양(docs/architecture.md 5.2)과 CSV 열 이름.

KEY_COLUMNS는 Trans CSV 10열의 계약 이름(라벨 제외). Patterns 거래를 Trans 행과 잇는 열이 없어서
이 10열 내용 전체를 키로 맞춘다.
"""

import pyarrow as pa

NAMESPACE = "eval"

KEY_COLUMNS = [
    "ts",
    "from_bank",
    "from_account",
    "to_bank",
    "to_account",
    "amount_received",
    "currency_received",
    "amount_paid",
    "currency_paid",
    "channel",
]
LABEL_COLUMN = "is_laundering"
TS_FORMAT = "%Y/%m/%d %H:%M"

TX_LABELS = pa.schema(
    [
        pa.field("tx_id", pa.int64(), nullable=False),
        pa.field("is_laundering", pa.bool_(), nullable=False),
        pa.field("pattern_id", pa.int32()),
    ]
)
PATTERNS = pa.schema(
    [
        pa.field("pattern_id", pa.int32(), nullable=False),
        pa.field("pattern_type", pa.string(), nullable=False),
        pa.field("tx_count", pa.int64(), nullable=False),
        pa.field("ts_start", pa.timestamp("us"), nullable=False),
        pa.field("ts_end", pa.timestamp("us"), nullable=False),
    ]
)
