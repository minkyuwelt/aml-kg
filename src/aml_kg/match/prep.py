"""이름을 비교 가능한 모양으로. 고객 쪽과 제재 쪽이 같은 함수를 지나야 공정하다.

name_norm    대문자, 구분 문자(공백·하이픈·점·쉼표·아포스트로피) 제거 → squash 변형이 그대로 일치
name_sorted  단어를 정렬해 붙임 → swap 변형이 그대로 일치
first3/last3 첫 단어·끝 단어 앞 3자: 블로킹 키(오타가 한쪽에 있어도 다른 쪽이 걸리게 둘 다)
birth_year   "1962-11-11" → "1962", 법인은 None
nationality  대문자 ISO 2자(KYC는 "KR", OpenSanctions는 "ru")
"""

import re

import pyarrow as pa

SEPARATORS = re.compile(r"[\s\-.,'’]+")
COLUMNS = ("unique_id", "entity_id", "name", "name_norm", "name_sorted", "first3", "last3",
           "birth_year", "nationality")  # fmt: skip


def norm(name: str) -> str:
    return SEPARATORS.sub("", name).upper()


def sorted_name(name: str) -> str:
    return "".join(sorted(SEPARATORS.sub(" ", name).upper().split()))


def record(uid: str, entity: str, name: str, birth: str | None, nat: str | None) -> dict:
    words = SEPARATORS.sub(" ", name).upper().split() or [""]
    return {
        "unique_id": uid,
        "entity_id": entity,
        "name": name,
        "name_norm": norm(name),
        "name_sorted": sorted_name(name),
        "first3": words[0][:3],
        "last3": words[-1][:3],
        "birth_year": birth[:4] if birth else None,
        "nationality": nat.upper() if nat else None,
    }


def customers(table: pa.Table) -> list[dict]:
    """aml.kyc_customers → 레코드. 고객 하나에 이름 하나."""
    return [
        record(r["entity_id"], r["entity_id"], r["name"], str(r["dob"]) if r["dob"] else None,
               r["nationality"])
        for r in table.to_pylist()
    ]  # fmt: skip


def sanctions(entities: pa.Table, names: pa.Table) -> list[dict]:
    """aml.sanctions + sanction_names → 이름마다 레코드 하나(별칭 포함). unique_id는 엔티티|번호"""
    meta = {r["entity_id"]: r for r in entities.to_pylist()}
    counter: dict[str, int] = {}
    out = []
    for r in names.to_pylist():
        e = meta.get(r["entity_id"])
        if e is None:
            continue
        i = counter[e["entity_id"]] = counter.get(e["entity_id"], 0) + 1
        out.append(
            record(f"{e['entity_id']}|{i}", e["entity_id"], r["name"], e["birth_date"],
                   e["nationality"])
        )  # fmt: skip
    return out
