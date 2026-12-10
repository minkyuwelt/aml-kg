"""합성 고객 일부의 이름을 제재 명단 이름의 변형으로 바꿔 심는다(2차 정답지).

고객 선택은 entity_id의 sha1 순서로 앞 N명(재실행 동일). 개인·개인사업자에는 Person 이름,
법인·조합에는 Company·Organization 이름을 심는다. 변형은 라틴 문자 이름에만 적용하므로
그런 이름만 후보로 쓴다. 정답은 eval.planted_matches에만 남긴다(safety.md).
"""

import hashlib
import random
import re

import pyarrow as pa

from aml_kg.kyc.schema import CUSTOMERS
from aml_kg.sanctions.schema import COMPANY_KINDS, PERSON_KINDS, PLANTED

LATIN = re.compile(r"^[A-Za-z][A-Za-z .'\-]+$")
SEPARATORS = re.compile(r"[ .'\-]")
VARIANTS = ("typo", "swap", "squash")


def typo(name: str, rng: random.Random) -> str:
    letters = [i for i, c in enumerate(name) if c.isalpha()]
    i = rng.choice(letters)
    repl = rng.choice([c for c in "abcdefghijklmnopqrstuvwxyz" if c != name[i].lower()])
    repl = repl.upper() if name[i].isupper() else repl
    return name[:i] + repl + name[i + 1 :]


def swap(name: str, rng: random.Random) -> str:
    parts = name.split()
    return " ".join([parts[-1], *parts[:-1]])


def squash(name: str, rng: random.Random) -> str:
    return SEPARATORS.sub("", name)


MUTATE = {"typo": typo, "swap": swap, "squash": squash}


def applicable(name: str) -> list[str]:
    """이름 모양에 맞는 변형만. 한 단어면 swap 불가, 구분 문자가 없으면 squash 불가."""
    out = ["typo"]
    if len(name.split()) > 1:
        out.append("swap")
    if SEPARATORS.search(name):
        out.append("squash")
    return out


def pick_customers(customers: pa.Table, n: int) -> list[dict]:
    rows = customers.to_pylist()
    rows.sort(key=lambda r: hashlib.sha1(r["entity_id"].encode()).hexdigest())
    return rows[:n]


def latin_names(sanctions: pa.Table, names: pa.Table, schemas: set[str]) -> list[tuple[str, str]]:
    """(entity_id, 이름). schemas에 속하고 라틴 문자인 이름만, entity_id 순으로 고정."""
    wanted = {r["entity_id"] for r in sanctions.to_pylist() if r["schema"] in schemas}
    out = [(r["entity_id"], r["name"]) for r in names.to_pylist() if r["entity_id"] in wanted]
    return sorted((e, n) for e, n in out if LATIN.match(n))


def plant(
    customers: pa.Table, sanctions: pa.Table, names: pa.Table, n: int = 300, seed: int = 0
) -> tuple[pa.Table, pa.Table]:
    """→ (이름이 바뀐 kyc_customers 전체, eval.planted_matches)."""
    rng = random.Random(seed)
    pool = {
        "person": latin_names(sanctions, names, {"Person"}),
        "company": latin_names(sanctions, names, {"Company", "Organization"}),
    }
    if not all(pool.values()):
        raise ValueError("심을 제재 이름이 없다(Person 또는 Company·Organization 라틴 이름 0개)")
    planted, new_name = [], {}
    for c in pick_customers(customers, n):
        assert c["kind"] in PERSON_KINDS | COMPANY_KINDS, c["kind"]
        group = "person" if c["kind"] in PERSON_KINDS else "company"
        sid, source = rng.choice(pool[group])
        variant = rng.choice(applicable(source))
        new_name[c["entity_id"]] = MUTATE[variant](source, rng)
        planted.append((c["entity_id"], sid, source, new_name[c["entity_id"]], variant))
    rows = [{**r, "name": new_name.get(r["entity_id"], r["name"])} for r in customers.to_pylist()]
    return (
        pa.Table.from_pylist(rows, CUSTOMERS),
        pa.Table.from_pylist([dict(zip(PLANTED.names, r, strict=True)) for r in planted], PLANTED),
    )
