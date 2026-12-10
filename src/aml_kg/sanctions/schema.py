"""제재 표 넷의 모양(architecture 5.2)."""

import pyarrow as pa

NAMESPACE = "aml"
EVAL_NAMESPACE = "eval"
SCHEMAS = ("Person", "Company", "Organization")  # 선박·주소 같은 부속 엔티티는 뺀다
NAME_KINDS = ("name", "alias", "weakAlias")
PERSON_KINDS = {"individual", "sole_proprietorship"}  # 고객 유형 → 심을 제재 schema
COMPANY_KINDS = {"corporation", "partnership"}

SANCTIONS = pa.schema(
    [
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("schema", pa.string(), nullable=False),
        pa.field("caption", pa.string(), nullable=False),
        pa.field("birth_date", pa.string()),  # "1962-11-11" 또는 "1962"처럼 부분 날짜라 문자열
        pa.field("nationality", pa.string()),
        pa.field("datasets", pa.list_(pa.string()), nullable=False),
        pa.field("snapshot", pa.string(), nullable=False),
    ]
)
SANCTION_NAMES = pa.schema(
    [
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("name", pa.string(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
    ]
)


def _side(prefix: str) -> list[pa.Field]:
    return [
        pa.field(f"{prefix}_id", pa.string(), nullable=False),
        pa.field(f"{prefix}_schema", pa.string(), nullable=False),
        pa.field(f"{prefix}_caption", pa.string(), nullable=False),
        pa.field(f"{prefix}_names", pa.list_(pa.string()), nullable=False),
        pa.field(f"{prefix}_birth_date", pa.string()),
        pa.field(f"{prefix}_nationality", pa.string()),
    ]


PAIRS = pa.schema(
    [
        pa.field("pair_id", pa.int64(), nullable=False),
        pa.field("judgement", pa.string(), nullable=False),  # positive | negative
        *_side("left"),
        *_side("right"),
    ]
)
PLANTED = pa.schema(
    [
        pa.field("customer_id", pa.string(), nullable=False),
        pa.field("sanction_id", pa.string(), nullable=False),
        pa.field("source_name", pa.string(), nullable=False),  # 변형 전 제재 이름
        pa.field("planted_name", pa.string(), nullable=False),
        pa.field("variant", pa.string(), nullable=False),  # typo | swap | squash
    ]
)
