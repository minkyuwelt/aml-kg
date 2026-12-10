"""GDS(Graph Data Science)로 계좌 그래프의 커뮤니티(Louvain)·중심성(PageRank)을 Account 속성으로.

흐름: 투영(project, 메모리 복사본) → 알고리즘 write → 투영 drop. 투영은 특수주체 계좌
(owner_kind = system)를 빼고, 계좌 쌍 사이 SENT를 하나로 합쳐 amount_paid 합을 가중치(weight)로
둔다(architecture 5.3).
`where`는 테스트용 추가 조건, `{n}` 자리에 노드 변수가 들어간다(예: "AND {n}.id STARTS WITH 'T-'").
"""

import logging

from neo4j import Driver

# 속성이 아직 없을 때 count(a.community)가 내는 "property key does not exist" 경고를 끈다.
logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)

GRAPH = "aml_accounts"
PROPERTIES = ("community", "pagerank")

ACCOUNTS = "MATCH (a:Account) WHERE a.owner_kind <> 'system' {where_a}"
PROJECT = (
    ACCOUNTS
    + """
OPTIONAL MATCH (a)-[s:SENT]->(b:Account) WHERE b.owner_kind <> 'system' {where_b}
WITH a, b, sum(s.amount_paid) AS weight
RETURN gds.graph.project($name, a, b, {relationshipProperties: {weight: weight}}) AS g"""
)
CONFIG = "{writeProperty: $prop, relationshipWeightProperty: 'weight'}"
WRITE = {
    "community": f"CALL gds.louvain.write($name, {CONFIG}) YIELD communityCount AS n",
    "pagerank": f"CALL gds.pageRank.write($name, {CONFIG}) YIELD ranIterations AS n",
}
# 미리 보기(--sample): 같은 투영에서 본 알고리즘을 stream으로 돌려 상위 5만 보고 쓰지 않는다.
WEIGHTED = "{relationshipWeightProperty: 'weight'}"
PREVIEW = {
    "크기 상위 커뮤니티(번호: 계좌 수)": f"CALL gds.louvain.stream($name, {WEIGHTED})"
    " YIELD communityId RETURN toString(communityId) AS id, count(*) AS v",
    "PageRank 상위 계좌": f"CALL gds.pageRank.stream($name, {WEIGHTED})"
    " YIELD nodeId, score RETURN gds.util.asNode(nodeId).id AS id, score AS v",
}
TOP = " ORDER BY v DESC LIMIT 5"
SUMMARY = (
    ACCOUNTS
    + """
RETURN count(*) AS accounts, count(a.community) AS community,
       count(a.pagerank) AS pagerank, count(DISTINCT a.community) AS communities"""
)
BIGGEST = (
    ACCOUNTS + " AND a.community IS NOT NULL"
    " RETURN a.community AS c, count(*) AS n ORDER BY n DESC LIMIT 1"
)
ESTIMATE = """CALL gds.graph.project.estimate('Account', 'SENT',
    {relationshipProperties: 'amount_paid'}) YIELD requiredMemory, nodeCount, relationshipCount"""


def render(query: str, where: str = "") -> str:
    """{where_a}/{where_b}만 채운다. str.format은 GDS 설정 맵의 중괄호까지 읽으므로 쓰지 않는다."""
    return query.replace("{where_a}", where.format(n="a")).replace("{where_b}", where.format(n="b"))


def _q(driver: Driver, query: str, where: str = "", **params) -> list[dict]:
    rows, _, _ = driver.execute_query(render(query, where), **params)
    return [r.data() for r in rows]


def check(driver: Driver) -> dict:
    """GDS 버전, 투영 메모리 상한(쌍으로 합치기 전 기준), 대상 계좌·SENT 수. 쓰지 않는다."""
    out = {"gds": _q(driver, "RETURN gds.version() AS v")[0]["v"]}
    est = _q(driver, ESTIMATE)[0]
    out["투영 메모리 상한(합치기 전)"] = est["requiredMemory"]
    out["Account 전체 / SENT 전체"] = f"{est['nodeCount']:,} / {est['relationshipCount']:,}"
    out["투영에 남는 계좌(비 system)"] = _q(driver, SUMMARY)[0]["accounts"]
    return out


def project(driver: Driver, name: str = GRAPH, where: str = "") -> dict:
    """투영을 (있으면 지우고) 새로 만든다. nodeCount·relationshipCount(쌍 수)를 돌려준다."""
    drop(driver, name)
    return _q(driver, PROJECT, where, name=name)[0]["g"]


def drop(driver: Driver, name: str = GRAPH) -> None:
    driver.execute_query("CALL gds.graph.drop($name, false)", name=name)


def write(driver: Driver, name: str = GRAPH) -> dict[str, int]:
    """Louvain → community, PageRank → pagerank. 다시 돌리면 덮어쓴다(멱등)."""
    return {p: _q(driver, WRITE[p], name=name, prop=p)[0]["n"] for p in PROPERTIES}


def sample(driver: Driver, name: str = GRAPH) -> dict[str, list[dict]]:
    """표 제목 → 상위 5행(id, v). 쓰지 않는다."""
    return {title: _q(driver, q + TOP, name=name) for title, q in PREVIEW.items()}


def summary(driver: Driver, where: str = "") -> dict:
    """끝 검증 재료: 대상 계좌 수, 속성이 있는 계좌 수, 커뮤니티 수, 가장 큰 커뮤니티."""
    out = _q(driver, SUMMARY, where)[0]
    big = _q(driver, BIGGEST, where)
    out["biggest"] = big[0]["n"] if big else 0
    return out


def passed(s: dict) -> bool:
    """비 system 계좌 전부에 두 속성이 있어야 통과. 계좌 0개는 통과가 아니다."""
    return s["accounts"] == s["community"] == s["pagerank"] > 0
