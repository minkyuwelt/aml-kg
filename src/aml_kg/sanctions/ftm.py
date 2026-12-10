"""FollowTheMoney(FtM) 엔티티를 표로 편다. 명단 파일과 Pairs의 left/right가 같은 구조다.

FtM은 속성값이 전부 리스트다(이름 여러 개, 생년 후보 여러 개). 엔티티 표에는 첫 값만,
이름은 sanction_names에 전부 넣는다. 파일은 JSON Lines(.json / .jsonl, .gz 허용).
"""

import gzip
import json
from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa

from aml_kg.sanctions.schema import NAME_KINDS, PAIRS, SANCTION_NAMES, SANCTIONS, SCHEMAS

BATCH = 50_000


def iter_json_lines(path: Path, limit: int | None = None) -> Iterator[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for i, line in enumerate(f):
            if limit is not None and i >= limit:
                return
            if line.strip():
                yield json.loads(line)


def first(entity: dict, *keys: str) -> str | None:
    props = entity.get("properties", {})
    for key in keys:
        if props.get(key):
            return props[key][0]
    return None


def names(entity: dict) -> list[tuple[str, str]]:
    """(이름, 종류) 목록. 같은 이름이 여러 종류에 있으면 먼저 나온 종류만."""
    props = entity.get("properties", {})
    seen: dict[str, str] = {}
    for kind in NAME_KINDS:
        for n in props.get(kind, []):
            seen.setdefault(n, kind)
    caption = entity.get("caption")
    if caption:
        seen.setdefault(caption, "name")
    return list(seen.items())


def is_target(entity: dict) -> bool:
    return bool(entity.get("target")) and entity.get("schema") in SCHEMAS


def read_sanctions(
    path: Path, snapshot: str, limit: int | None = None
) -> tuple[pa.Table, pa.Table]:
    """명단 파일 → (sanctions, sanction_names). limit은 읽는 줄 수(필터 전)."""
    rows, name_rows = [], []
    for e in iter_json_lines(path, limit):
        if not is_target(e):
            continue
        rows.append(
            {
                "entity_id": e["id"],
                "schema": e["schema"],
                "caption": e["caption"],
                "birth_date": first(e, "birthDate", "incorporationDate"),
                "nationality": first(e, "nationality", "country", "jurisdiction"),
                "datasets": e.get("datasets", []),
                "snapshot": snapshot,
            }
        )
        name_rows += [{"entity_id": e["id"], "name": n, "kind": k} for n, k in names(e)]
    return (
        pa.Table.from_pylist(rows, SANCTIONS),
        pa.Table.from_pylist(name_rows, SANCTION_NAMES),
    )


def _side(prefix: str, e: dict) -> dict:
    return {
        f"{prefix}_id": e["id"],
        f"{prefix}_schema": e["schema"],
        f"{prefix}_caption": e["caption"],
        f"{prefix}_names": [n for n, _ in names(e)],
        f"{prefix}_birth_date": first(e, "birthDate", "incorporationDate"),
        f"{prefix}_nationality": first(e, "nationality", "country", "jurisdiction"),
    }


def read_pairs(path: Path, limit: int | None = None) -> pa.Table:
    """Pairs JSON Lines → eval.sanction_pairs. 75만 쌍이라 BATCH 단위로 모아 붙인다."""
    batches, rows = [], []
    for i, p in enumerate(iter_json_lines(path, limit)):
        rows.append(
            {"pair_id": i, "judgement": p["judgement"]}
            | _side("left", p["left"])
            | _side("right", p["right"])
        )
        if len(rows) == BATCH:
            batches.append(pa.RecordBatch.from_pylist(rows, PAIRS))
            rows = []
    if rows:
        batches.append(pa.RecordBatch.from_pylist(rows, PAIRS))
    return pa.Table.from_batches(batches, PAIRS)
