"""제재 적재기 규칙: target·schema 필터, 이름 펴기, Pairs 양쪽, 심기 재현성·정답 일치."""

import gzip
import json
from pathlib import Path

import pyarrow as pa
import pytest

from aml_kg.kyc.schema import CUSTOMERS
from aml_kg.sanctions.ftm import read_pairs, read_sanctions
from aml_kg.sanctions.plant import VARIANTS, plant

PERSON = {
    "id": "ofac-1",
    "caption": "Aliasghar Norouzi",
    "schema": "Person",
    "datasets": ["us_ofac_sdn"],
    "target": True,
    "properties": {
        "name": ["Aliasghar Norouzi", "NOROUZI, Aliasghar"],
        "alias": ["Ali Asghar Norowzi", "Aliasghar Norouzi"],
        "birthDate": ["1962-11-11"],
        "nationality": ["ir"],
    },
}
COMPANY = {
    "id": "eu-2",
    "caption": "Acme Holding Ltd",
    "schema": "Company",
    "datasets": ["eu_fsf"],
    "target": True,
    "properties": {"name": ["Acme Holding Ltd"], "jurisdiction": ["ru"]},
}
VESSEL = {**COMPANY, "id": "v-3", "schema": "Vessel"}
NON_TARGET = {**PERSON, "id": "p-4", "target": False}


def write_lines(path: Path, rows: list[dict]) -> Path:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)
    return path


@pytest.fixture
def listed(tmp_path: Path):
    return read_sanctions(
        write_lines(tmp_path / "s.json", [PERSON, COMPANY, VESSEL, NON_TARGET]), "snap"
    )


def test_keeps_only_targets_of_three_schemas(listed) -> None:
    ents, _ = listed
    assert ents["entity_id"].to_pylist() == ["ofac-1", "eu-2"]
    assert ents["nationality"].to_pylist() == ["ir", "ru"]
    assert ents["snapshot"].to_pylist() == ["snap", "snap"]


def test_names_are_deduplicated_with_first_kind(listed) -> None:
    _, names = listed
    rows = {r["name"]: r["kind"] for r in names.to_pylist() if r["entity_id"] == "ofac-1"}
    assert rows == {
        "Aliasghar Norouzi": "name",
        "NOROUZI, Aliasghar": "name",
        "Ali Asghar Norowzi": "alias",
    }


def test_pairs_have_both_sides(tmp_path: Path) -> None:
    pairs = read_pairs(
        write_lines(
            tmp_path / "p.json.gz",
            [
                {"left": PERSON, "right": {**PERSON, "id": "gb-9"}, "judgement": "positive"},
                {"left": PERSON, "right": COMPANY, "judgement": "negative"},
            ],
        )
    )
    assert pairs["judgement"].to_pylist() == ["positive", "negative"]
    assert pairs["right_id"].to_pylist() == ["gb-9", "eu-2"]
    assert len(pairs["left_names"][0].as_py()) == 3


@pytest.fixture
def customers() -> pa.Table:
    kinds = ["individual", "corporation", "sole_proprietorship", "partnership"] * 5
    return pa.Table.from_pylist(
        [
            {
                "entity_id": f"8{i:08X}",
                "kind": k,
                "name": f"Fake {i}",
                "dob": None,
                "nationality": "KR",
            }
            for i, k in enumerate(kinds)
        ],
        CUSTOMERS,
    )


def test_plant_is_reproducible_and_truth_matches(listed, customers) -> None:
    ents, names = listed
    a, truth = plant(customers, ents, names, n=6)
    b, _ = plant(customers, ents, names, n=6)
    assert a.equals(b)
    assert truth.num_rows == 6 and a.num_rows == customers.num_rows
    by_id = {r["entity_id"]: r for r in a.to_pylist()}
    for r in truth.to_pylist():
        assert by_id[r["customer_id"]]["name"] == r["planted_name"] != r["source_name"]
        assert r["variant"] in VARIANTS
    person_ids = {r["customer_id"] for r in truth.to_pylist() if r["sanction_id"] == "ofac-1"}
    assert all(by_id[c]["kind"] in {"individual", "sole_proprietorship"} for c in person_ids)
