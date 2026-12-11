"""Neo4j 쓰기. 전부 MERGE라 두 번 돌려도 같다(멱등). 주소·비밀번호는 settings.neo4j_*."""

from neo4j import Driver, GraphDatabase
from neo4j.exceptions import ServiceUnavailable

from aml_kg.graph.rdf import Batch
from aml_kg.settings import settings

# 유일 제약 = 색인. MERGE가 이 키로 찾으므로 적재 전에 있어야 느려지지 않는다.
KEYS = {"Bank": "code", "Account": "id", "Customer": "id", "Person": "id", "SystemEntity": "id"}

# 묶음 하나를 쓰는 순서. 관계는 양 끝 노드가 있어야 하므로 은행 → 계좌 → 소유자 → 대표자.
MERGES = {
    "banks": "UNWIND $rows AS r MERGE (b:Bank {code: r.code}) SET b.name = r.name",
    "accounts": """UNWIND $rows AS r
        MERGE (a:Account {id: r.account_id})
        SET a.bank = r.bank, a.number = r.number, a.owner_kind = r.owner_kind
        WITH a, r MATCH (b:Bank {code: r.bank}) MERGE (a)-[:AT]->(b)""",
    "customers": """UNWIND $rows AS r
        MERGE (c:Customer {id: r.entity_id})
        SET c.kind = r.kind, c.name = r.name, c.dob = r.dob, c.nationality = r.nationality
        WITH c, r UNWIND r.accounts AS aid
        MATCH (a:Account {id: aid}) MERGE (c)-[:OWNS]->(a)""",
    "systems": """UNWIND $rows AS r
        MERGE (s:SystemEntity {id: r.entity_id}) SET s.kind = r.kind, s.name = r.name""",
    "persons": """UNWIND $rows AS r
        MERGE (p:Person {id: r.person_id})
        SET p.name = r.name, p.dob = r.dob, p.nationality = r.nationality
        WITH p, r MATCH (c:Customer {id: r.represents}) MERGE (p)-[:REPRESENTS]->(c)""",
}
# Batch 필드 → (RDF 노드 종류, 행의 키 열). 위반 노드를 행에서 빼는 데 쓴다.
ROW_KEYS = {
    "banks": ("bank", "code"),
    "accounts": ("account", "account_id"),
    "customers": ("customer", "entity_id"),
    "systems": ("system", "entity_id"),
    "persons": ("person", "person_id"),
}


# 거래 한 건 = SENT 관계 하나(architecture 5.3). tx_id로 MERGE하므로 두 번 돌려도 같다.
MERGE_SENT = """UNWIND $rows AS r
    MATCH (a:Account {id: r.from_id}) MATCH (b:Account {id: r.to_id})
    MERGE (a)-[s:SENT {tx_id: r.tx_id}]->(b)
    SET s.ts = r.ts, s.amount_paid = r.amount_paid, s.currency_paid = r.currency_paid,
        s.amount_received = r.amount_received, s.currency_received = r.currency_received,
        s.channel = r.channel"""
SENT_FIELDS = ("tx_id", "ts", "from_id", "to_id", "currency_paid", "currency_received", "channel")


def sent_row(row: dict) -> dict:
    """Neo4j 드라이버가 못 보내는 Decimal은 float로."""
    out = {k: row[k] for k in SENT_FIELDS}
    out["amount_paid"], out["amount_received"] = (
        float(row["amount_paid"]),
        float(row["amount_received"]),
    )
    return out


def connect() -> Driver:
    """Neo4j 드라이버. 안 떠 있으면 traceback 대신 한 줄(graph 프로필)."""
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        driver.verify_connectivity()
    except ServiceUnavailable:
        raise SystemExit(
            f"Neo4j 접속 실패({settings.neo4j_uri}). `make up P=graph` 뒤 다시 실행"
        ) from None
    return driver


def ensure_constraints(driver: Driver) -> None:
    for label, key in KEYS.items():
        driver.execute_query(
            f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE"
        )
    driver.execute_query(
        "CREATE CONSTRAINT sent_tx_id IF NOT EXISTS FOR ()-[s:SENT]-() REQUIRE s.tx_id IS UNIQUE"
    )


def account_ids(driver: Driver) -> tuple[set[str]]:
    """적재된 계좌 id 전부. 거래 검사 워커의 초기화 인자라 튜플로 돌려준다."""
    rows, _, _ = driver.execute_query("MATCH (a:Account) RETURN a.id AS id")
    return ({r["id"] for r in rows},)


def write(driver: Driver, batch: Batch, skip: set[tuple[str, str]]) -> dict[str, int]:
    """위반 노드(종류, 키)를 뺀 행을 MERGE하고 종류별 쓴 행 수를 돌려준다."""
    written = {}
    for field, (kind, key) in ROW_KEYS.items():
        rows = [r for r in getattr(batch, field) if (kind, r[key]) not in skip]
        if rows:
            driver.execute_query(MERGES[field], rows=rows)
        written[kind] = len(rows)
    return written


def counts(driver: Driver) -> dict[str, int]:
    """라벨별 노드 수와 종류별 관계 수를 한 dict로."""
    nodes, _, _ = driver.execute_query("MATCH (n) RETURN labels(n)[0] AS k, count(*) AS n")
    rels, _, _ = driver.execute_query("MATCH ()-[r]->() RETURN type(r) AS k, count(*) AS n")
    return {r["k"]: r["n"] for r in nodes + rels}
