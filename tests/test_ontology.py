"""온톨로지 v1: 문법, 5.3 표와 일치, 정의문 전부, 합성 표본 통과, 틀린 표본 7종이 각 규칙에 걸림."""

import re
from decimal import Decimal
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

from aml_kg.graph.ontology import AML, KIND, load, neo4j_name, validate

ARCH = Path("docs/architecture.md").read_text()
DATA_MEMO = Path("docs/data/ibm-aml-hi-small.md").read_text()
EX = "https://aml-kg.local/data/"


def node(kind: str, key: str) -> URIRef:
    return URIRef(f"{EX}{kind}/{key}")


def sample() -> Graph:
    """계좌 3(고객 2, 창구 1), 고객 2, 특수주체 1, 대표자 1, 은행 2, 거래 2. 전부 합성."""
    g = Graph()
    b1, b2 = node("bank", "010"), node("bank", "021")
    g.add((b1, RDF.type, AML.Bank)), g.add((b1, AML.code, Literal("010")))
    g.add((b2, RDF.type, AML.Bank)), g.add((b2, AML.code, Literal("021")))
    accounts = {
        "010:A1": (b1, KIND.customer),
        "021:A2": (b2, KIND.customer),
        "010:S1": (b1, KIND.system),
    }
    for key, (bank, owner) in accounts.items():
        a = node("account", key)
        g.add((a, RDF.type, AML.Account))
        g.add((a, AML.id, Literal(key)))
        g.add((a, AML.bank, Literal(key.split(":")[0])))
        g.add((a, AML.number, Literal(key.split(":")[1])))
        g.add((a, AML.at, bank))
        g.add((a, AML.ownerKind, owner))
    c1, c2 = node("customer", "C1"), node("customer", "C2")
    for c, kind, name, acct in (
        (c1, KIND.individual, "홍길동(합성)", "010:A1"),
        (c2, KIND.corporation, "합성상사", "021:A2"),
    ):
        g.add((c, RDF.type, AML.Customer)), g.add((c, AML.kind, kind))
        g.add((c, AML.name, Literal(name))), g.add((c, AML.owns, node("account", acct)))
    s = node("system", "S")
    g.add((s, RDF.type, AML.SystemEntity)), g.add((s, AML.kind, KIND.country))
    p = node("person", "P1")
    (
        g.add((p, RDF.type, AML.Person)),
        g.add((p, AML.name, Literal("김대표(합성)"))),
        g.add((p, AML.represents, c2)),
    )
    for i, (src, dst, ch) in enumerate(
        ((("010:A1", "021:A2", KIND.ACH)), ("021:A2", "010:S1", KIND.Bitcoin)), 1
    ):
        t = node("tx", str(i))
        g.add((t, RDF.type, AML.Transaction))
        g.add((t, AML.txId, Literal(i)))
        g.add((t, AML.ts, Literal("2022-09-01T00:20:00", datatype=XSD.dateTime)))
        g.add((t, AML.amountPaid, Literal(Decimal("9800.00"))))
        g.add((t, AML.currencyPaid, Literal("US Dollar")))
        g.add((t, AML.amountReceived, Literal(Decimal("9800.00"))))
        g.add((t, AML.currencyReceived, Literal("US Dollar")))
        g.add((t, AML.channel, ch))
        g.add((t, AML["from"], node("account", src)))
        g.add((t, AML.to, node("account", dst)))
    return g


@pytest.fixture(scope="module")
def ontology() -> Graph:
    return load("aml-core")


@pytest.fixture(scope="module")
def shapes() -> Graph:
    return load("shapes")


def test_ttl_parse_and_sizes(ontology: Graph, shapes: Graph) -> None:
    assert len(list(ontology.subjects(RDF.type, OWL.Class))) == 8
    assert len(list(shapes.subjects(RDF.type, SH_NODE_SHAPE))) == 5


SH_NODE_SHAPE = URIRef("http://www.w3.org/ns/shacl#NodeShape")


def test_matches_architecture_5_3(ontology: Graph) -> None:
    section = ARCH.split("### 5.3")[1].split("### 5.4")[0]
    doc_labels = set(re.findall(r"`(\w+)\{", section)) | set(re.findall(r"\(:(\w+)\)", section))
    doc_rels = set(re.findall(r"\[:(\w+)", section))
    labels = {neo4j_name(c, ontology) for c in ontology.subjects(RDF.type, OWL.Class)} - {
        "Party",
        "Transaction",
    }
    rels = {neo4j_name(p, ontology) for p in ontology.subjects(RDF.type, OWL.ObjectProperty)}
    rels = {r for r in rels if r.isupper()} - {"FROM", "TO"} | {"SENT"}
    assert labels == doc_labels, labels ^ doc_labels
    assert rels == doc_rels, rels ^ doc_rels


def test_every_term_has_korean_definition(ontology: Graph) -> None:
    terms = set()
    for t in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty, SKOS.ConceptScheme):
        terms |= set(ontology.subjects(RDF.type, t))
    missing = [str(t) for t in terms if ontology.value(t, RDFS.comment) is None]
    missing += [
        str(c)
        for c in ontology.subjects(RDF.type, SKOS.Concept)
        if ontology.value(c, SKOS.definition) is None
    ]
    assert missing == []


def test_channels_match_data_memo(ontology: Graph) -> None:
    table = DATA_MEMO.split("| Payment Format | 건수 |")[1].split("| 합계")[0]
    memo = {
        row.split("|")[1].strip()
        for row in table.strip().splitlines()
        if row.startswith("| ") and "---" not in row
    }
    channels = {
        str(ontology.value(c, SKOS.prefLabel))
        for c in ontology.subjects(SKOS.inScheme, AML.Channel)
    }
    assert channels == memo


def test_sample_passes(shapes: Graph) -> None:
    assert validate(sample(), shapes) == []


def broken(rule: int) -> Graph:
    g = sample()
    a1, s1, c1, s, p, t1 = (
        node("account", "010:A1"),
        node("account", "010:S1"),
        node("customer", "C1"),
        node("system", "S"),
        node("person", "P1"),
        node("tx", "1"),
    )
    match rule:
        case 2:  # bank 코드와 at 은행이 다름
            g.set((a1, AML.bank, Literal("999")))
        case 3:
            g.set((a1, AML.ownerKind, KIND.individual))
        case 4:
            g.set((c1, AML.kind, Literal("individual")))  # 개념이 아닌 문자열
        case 7:
            g.add((s, AML.owns, s1))
        case 8:
            g.remove((c1, AML.owns, a1))  # 고객 계좌에 소유자 없음
        case 10:
            g.set((p, AML.represents, c1))  # 개인을 대표
        case 11:
            g.add((t1, AML.isLaundering, Literal(True)))  # 라벨 유입
    return g


@pytest.mark.parametrize("rule", [2, 3, 4, 7, 8, 10, 11])
def test_broken_sample_hits_rule(shapes: Graph, rule: int) -> None:
    rules = {v.rule for v in validate(broken(rule), shapes)}
    assert rule in rules, rules


def test_rule_11_blocks_any_label_name(shapes: Graph) -> None:
    for name in ("isLaundering", "label", "is_fraud", "patternId"):
        g = sample()
        g.add((node("tx", "1"), AML[name], Literal(1)))
        assert 11 in {v.rule for v in validate(g, shapes)}, name
