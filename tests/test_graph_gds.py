"""GDS 호출 모듈. Cypher 조립과 끝 검증 판정은 단위, 실제 GDS는 통합(플러그인이 있는 Neo4j, 맥)."""

import pytest

from aml_kg.graph import gds, store

WHERE = "AND {n}.id STARTS WITH 'T-'"


def test_where_fragment_goes_to_both_ends():
    text = gds.render(gds.PROJECT, WHERE)
    assert "a.owner_kind <> 'system' AND a.id STARTS WITH 'T-'" in text
    assert "b.owner_kind <> 'system' AND b.id STARTS WITH 'T-'" in text
    assert "{relationshipProperties: {weight: weight}}" in text


def test_render_keeps_gds_config_braces():
    """설정 맵 중괄호가 자리표시자로 읽히면 KeyError(맥 첫 실행에서 난 버그)."""
    for q in (gds.ESTIMATE, *gds.WRITE.values(), *gds.PREVIEW.values()):
        assert gds.render(q) == q
    assert "{where_a}" not in gds.render(gds.SUMMARY)


def test_passed_requires_every_account_to_have_both_properties():
    assert gds.passed({"accounts": 3, "community": 3, "pagerank": 3})
    assert not gds.passed({"accounts": 3, "community": 3, "pagerank": 2})
    assert not gds.passed({"accounts": 0, "community": 0, "pagerank": 0})  # 빈 그래프는 통과 아님


@pytest.mark.integration
def test_project_write_summary_on_toy_graph():
    """T- 계좌 셋(A→B 두 번, B→C)으로 투영 → 쓰기 → 끝 검증. 끝에 지운다."""
    driver = store.connect()
    try:
        driver.execute_query("RETURN gds.version()")
    except Exception:
        pytest.skip("GDS 플러그인 없음")
    driver.execute_query(
        """MERGE (a:Account {id: 'T-A'}) SET a.owner_kind = 'customer'
        MERGE (b:Account {id: 'T-B'}) SET b.owner_kind = 'customer'
        MERGE (c:Account {id: 'T-C'}) SET c.owner_kind = 'customer'
        MERGE (a)-[:SENT {tx_id: 'T-1', amount_paid: 10.0}]->(b)
        MERGE (a)-[:SENT {tx_id: 'T-2', amount_paid: 5.0}]->(b)
        MERGE (b)-[:SENT {tx_id: 'T-3', amount_paid: 1.0}]->(c)"""
    )
    try:
        g = gds.project(driver, "t_gds", WHERE)
        assert (g["nodeCount"], g["relationshipCount"]) == (3, 2)  # A→B 둘이 쌍 하나로
        gds.write(driver, "t_gds")
        s = gds.summary(driver, WHERE)
        assert gds.passed(s) and s["accounts"] == 3
    finally:
        gds.drop(driver, "t_gds")
        driver.execute_query("MATCH (a:Account) WHERE a.id STARTS WITH 'T-' DETACH DELETE a")
        driver.close()
