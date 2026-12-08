"""주체(entity)마다 합성 KYC를 만든다. 시드는 entity_id라 재실행해도 같은 사람이 나온다.

국적은 NATIONALITIES의 가중 추출, 이름은 그 국적의 Faker locale. 개인·개인사업자는 사람 이름 + 생년,
법인·조합은 회사 이름(생년 없음). 법인에는 대표자 1명을 붙인다. 실제 인물과 무관하다.
"""

import random
from dataclasses import dataclass
from datetime import date

import pyarrow as pa
from faker import Faker

from aml_kg.kyc.schema import CUSTOMER_KINDS, CUSTOMERS, PERSONS, SYSTEM_ENTITIES, SYSTEM_KINDS

# 국적: 가중치, Faker locale
NATIONALITIES = {
    "KR": (30, "ko_KR"),
    "US": (15, "en_US"),
    "JP": (10, "ja_JP"),
    "CN": (10, "zh_CN"),
    "GB": (8, "en_GB"),
    "DE": (7, "de_DE"),
    "FR": (5, "fr_FR"),
    "BR": (5, "pt_BR"),
    "IN": (5, "en_IN"),
    "RU": (5, "ru_RU"),
}
DOB_RANGE = (date(1950, 1, 1), date(2004, 12, 31))
_FAKERS = {loc: Faker(loc) for _, loc in NATIONALITIES.values()}
_CODES = list(NATIONALITIES)
_WEIGHTS = [w for w, _ in NATIONALITIES.values()]


@dataclass(frozen=True)
class Identity:
    name: str
    dob: date | None
    nationality: str


def identity(entity_id: str, kind: str, salt: int = 0) -> Identity:
    """entity_id(16진수)와 salt로 시드를 고정해 같은 입력이면 같은 사람."""
    seed = int(entity_id, 16) * 7 + salt
    rng = random.Random(seed)
    nat = rng.choices(_CODES, _WEIGHTS)[0]
    fake = _FAKERS[NATIONALITIES[nat][1]]
    fake.seed_instance(seed)
    if kind in ("corporation", "partnership"):
        return Identity(fake.company(), None, nat)
    return Identity(fake.name(), fake.date_between(*DOB_RANGE), nat)


def synthesize(accounts: pa.Table) -> tuple[pa.Table, pa.Table, pa.Table]:
    """accounts(entity_id, entity_kind, …) → (kyc_customers, kyc_persons, kyc_system_entities)."""
    entities = (
        accounts.select(["entity_id", "entity_kind", "entity_name"])
        .group_by("entity_id")
        .aggregate(
            [("entity_kind", "min"), ("entity_name", "min")]
        )  # 주체 안에서 값이 같아 min = 그 값
        .sort_by("entity_id")
    )
    customers, persons, systems = [], [], []
    for row in entities.to_pylist():
        eid, kind, name = row["entity_id"], row["entity_kind_min"], row["entity_name_min"]
        if kind in SYSTEM_KINDS:
            systems.append((eid, kind, name))  # 'Country #1' 원본 표기. 합성하지 않음
            continue
        assert kind in CUSTOMER_KINDS, kind
        me = identity(eid, kind)
        customers.append((eid, kind, me.name, me.dob, me.nationality))
        if kind == "corporation":
            rep = identity(eid, "individual", salt=1)
            persons.append((f"P-{eid}", rep.name, rep.dob, rep.nationality, eid))
    return (
        pa.Table.from_pylist(
            [dict(zip(CUSTOMERS.names, r, strict=True)) for r in customers], CUSTOMERS
        ),
        pa.Table.from_pylist([dict(zip(PERSONS.names, r, strict=True)) for r in persons], PERSONS),
        pa.Table.from_pylist(
            [dict(zip(SYSTEM_ENTITIES.names, r, strict=True)) for r in systems], SYSTEM_ENTITIES
        ),
    )
