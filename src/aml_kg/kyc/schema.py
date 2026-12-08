"""kyc 네 표의 모양(architecture 5.2)과 accounts CSV 열."""

import pyarrow as pa

NAMESPACE = "aml"
ACCOUNTS_HEADER = ["Bank Name", "Bank ID", "Account Number", "Entity ID", "Entity Name"]

# Entity Name의 "<유형> #<번호>" → 온톨로지 kind (aml-core.ttl)
ENTITY_KINDS = {
    "Individual": "individual",
    "Corporation": "corporation",
    "Partnership": "partnership",
    "Sole Proprietorship": "sole_proprietorship",
    "Country": "country",
    "Direct": "direct",
}
CUSTOMER_KINDS = {"individual", "corporation", "partnership", "sole_proprietorship"}
SYSTEM_KINDS = {"country", "direct"}

ACCOUNTS = pa.schema(
    [
        pa.field("account_id", pa.string(), nullable=False),
        pa.field("bank", pa.string(), nullable=False),
        pa.field("number", pa.string(), nullable=False),
        pa.field("bank_name", pa.string(), nullable=False),
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("entity_kind", pa.string(), nullable=False),
        pa.field(
            "entity_name", pa.string(), nullable=False
        ),  # 원본 "Corporation #33520". 사람 정보 아님
    ]
)
CUSTOMERS = pa.schema(
    [
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("name", pa.string(), nullable=False),
        pa.field("dob", pa.date32()),
        pa.field("nationality", pa.string(), nullable=False),
    ]
)
PERSONS = pa.schema(
    [
        pa.field("person_id", pa.string(), nullable=False),
        pa.field("name", pa.string(), nullable=False),
        pa.field("dob", pa.date32(), nullable=False),
        pa.field("nationality", pa.string(), nullable=False),
        pa.field("represents", pa.string(), nullable=False),
    ]
)
SYSTEM_ENTITIES = pa.schema(
    [
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("name", pa.string(), nullable=False),
    ]
)
