"""KYC 적재기 규칙: 은행 코드 변환, 유형 추출, 합성 재현성, 특수주체 분리, 온톨로지 SHACL 통과."""

from pathlib import Path

import pytest

from aml_kg.kyc.accounts import entity_kind, read_accounts, to_tx_bank
from aml_kg.kyc.synth import identity, synthesize

CSV = """Bank Name,Bank ID,Account Number,Entity ID,Entity Name
Portugal Bank #4507,331579,80B779D80,80062E240,Sole Proprietorship #50438
Canada Bank #27,210,809D86900,800C998A0,Corporation #33520
Canada Bank #27,210,809D86901,800C998A0,Corporation #33520
Crytpo Bank,10,80FE99800,800FE9980,Country #1
Japan Bank #1,11,80AAAAAA0,8011111A0,Individual #7
"""


@pytest.fixture
def accounts(tmp_path: Path):
    p = tmp_path / "accounts.csv"
    p.write_text(CSV)
    return read_accounts(p)


def test_bank_code_matches_transactions_format(accounts) -> None:
    assert to_tx_bank("210") == "0210" and to_tx_bank("331579") == "0331579"
    assert accounts["account_id"].to_pylist()[:2] == ["0331579:80B779D80", "0210:809D86900"]


def test_entity_kind_parsing() -> None:
    assert entity_kind("Sole Proprietorship #50438") == "sole_proprietorship"
    assert entity_kind("Country #1") == "country"
    with pytest.raises(ValueError):
        entity_kind("Alien #1")


def test_identity_is_deterministic_and_kind_aware() -> None:
    a, b = identity("800C998A0", "corporation"), identity("800C998A0", "corporation")
    assert a == b and a.dob is None
    rep = identity("800C998A0", "individual", salt=1)
    assert rep.dob is not None and rep.name != a.name
    assert identity("8011111A0", "individual").dob is not None


def test_synthesize_splits_customers_persons_systems(accounts) -> None:
    customers, persons, systems = synthesize(accounts)
    assert customers.num_rows == 3  # 법인(계좌 2개 → 주체 1) + 개인사업자 + 개인
    assert persons.num_rows == 1 and persons["represents"][0].as_py() == "800C998A0"
    assert systems.to_pylist() == [
        {"entity_id": "800FE9980", "kind": "country", "name": "Country #1"}
    ]
    assert "800FE9980" not in customers["entity_id"].to_pylist()


def test_synthetic_sample_passes_shacl(accounts) -> None:
    """합성 결과가 온톨로지 규칙(4, 5, 6, 7, 10)을 만족한다."""
    from rdflib import Graph, Literal, URIRef
    from rdflib.namespace import RDF, XSD

    from aml_kg.graph.ontology import AML, KIND, validate

    customers, persons, systems = synthesize(accounts)
    g = Graph()
    for r in customers.to_pylist():
        c = URIRef(f"https://aml-kg.local/data/customer/{r['entity_id']}")
        g.add((c, RDF.type, AML.Customer)), g.add((c, AML.kind, KIND[r["kind"]]))
        g.add((c, AML.name, Literal(r["name"])))
        if r["dob"]:
            g.add((c, AML.dob, Literal(r["dob"], datatype=XSD.date)))
    for r in persons.to_pylist():
        p = URIRef(f"https://aml-kg.local/data/person/{r['person_id']}")
        g.add((p, RDF.type, AML.Person)), g.add((p, AML.name, Literal(r["name"])))
        g.add((p, AML.represents, URIRef(f"https://aml-kg.local/data/customer/{r['represents']}")))
    for r in systems.to_pylist():
        s = URIRef(f"https://aml-kg.local/data/system/{r['entity_id']}")
        g.add((s, RDF.type, AML.SystemEntity)), g.add((s, AML.kind, KIND[r["kind"]]))
    assert validate(g) == []
