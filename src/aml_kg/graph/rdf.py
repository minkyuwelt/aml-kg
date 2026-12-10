"""창고 표의 행(dict)을 온톨로지 RDF로 바꾼다. 적재기는 묶음마다 이 그래프를 SHACL 검사에 넣는다.

노드 URI는 https://aml-kg.local/data/<종류>/<키>. 위반의 focusNode가 이 URI로 돌아오므로
key_of()로 다시 (종류, 키)를 꺼내 그 행만 Neo4j에서 뺀다.
"""

from dataclasses import dataclass, field

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from aml_kg.graph.ontology import AML, KIND

DATA = "https://aml-kg.local/data/"


@dataclass
class Batch:
    """소유 주체 기준 묶음. 계좌와 소유자가 같은 묶음에 있어야 규칙 8을 검사할 수 있다."""

    index: int
    banks: list[dict] = field(default_factory=list)  # code, name
    accounts: list[dict] = field(default_factory=list)  # account_id, bank, number, owner_kind
    customers: list[dict] = field(default_factory=list)  # entity_id, kind, name, dob, …, accounts
    persons: list[dict] = field(
        default_factory=list
    )  # person_id, name, dob, nationality, represents
    systems: list[dict] = field(default_factory=list)  # entity_id, kind, name


def node(kind: str, key: str) -> URIRef:
    return URIRef(f"{DATA}{kind}/{key}")


def key_of(uri: str) -> tuple[str, str]:
    """'…/data/account/010:A1' → ('account', '010:A1'). 거래는 ('tx', '<tx_id>')."""
    kind, key = uri.removeprefix(DATA).split("/", 1)
    return kind, key


def _add(g: Graph, n: URIRef, cls: URIRef, **literals) -> URIRef:
    g.add((n, RDF.type, cls))
    for name, value in literals.items():
        if value is not None:
            g.add((n, AML[name], Literal(value)))
    return n


def entity_graph(batch: Batch) -> Graph:
    g = Graph()
    for b in batch.banks:
        _add(g, node("bank", b["code"]), AML.Bank, code=b["code"])
    for a in batch.accounts:
        n = node("account", a["account_id"])
        _add(g, n, AML.Account, id=a["account_id"], bank=a["bank"], number=a["number"])
        g.add((n, AML.at, node("bank", a["bank"])))
        g.add((n, AML.ownerKind, KIND[a["owner_kind"]]))
    for c in batch.customers:
        n = node("customer", c["entity_id"])
        _add(g, n, AML.Customer, id=c["entity_id"], **_kyc(c))
        g.add((n, AML.kind, KIND[c["kind"]]))
        for aid in c["accounts"]:
            g.add((n, AML.owns, node("account", aid)))
    for p in batch.persons:
        n = node("person", p["person_id"])
        _add(g, n, AML.Person, id=p["person_id"], **_kyc(p))
        g.add((n, AML.represents, node("customer", p["represents"])))
    for s in batch.systems:
        n = _add(g, node("system", s["entity_id"]), AML.SystemEntity, id=s["entity_id"])
        g.add((n, AML.kind, KIND[s["kind"]]))
    return g


TX_LITERALS = ("txId", "ts", "amountPaid", "currencyPaid", "amountReceived", "currencyReceived")
TX_COLUMNS = ("tx_id", "ts", "amount_paid", "currency_paid", "amount_received", "currency_received")


def tx_graph(rows: list[dict], accounts: set[str]) -> Graph:
    """거래 행 → Transaction 노드. from/to 계좌는 accounts에 있을 때만 Account 타입을 받는다.

    없는 계좌는 타입이 없어 규칙 9(sh:class aml:Account)에 걸린다. channel의 공백은 '_'로
    (kind:Credit_Card). 같은 계좌 URI는 rdflib가 합치므로 거래마다 더해도 그래프는 커지지 않는다.
    """
    g = Graph()
    for r in rows:
        n = _add(
            g,
            node("tx", r["tx_id"]),
            AML.Transaction,
            **dict(zip(TX_LITERALS, map(r.get, TX_COLUMNS), strict=True)),
        )
        if r["channel"] is not None:
            g.add((n, AML.channel, KIND[r["channel"].replace(" ", "_")]))
        for prop, aid in ((AML["from"], r["from_id"]), (AML.to, r["to_id"])):
            g.add((n, prop, node("account", aid)))
            if aid in accounts:
                g.add((node("account", aid), RDF.type, AML.Account))
    return g


def _kyc(row: dict) -> dict:
    return {k: row[k] for k in ("name", "dob", "nationality")}
