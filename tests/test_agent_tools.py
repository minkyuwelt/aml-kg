"""조사 도구의 모양 함수·인용 검사·읽기 전용 관문. 장난감 데이터, 외부 서비스 없음."""

from datetime import date, datetime

import pytest

from aml_kg.agent import tools
from aml_kg.agent.facts import Fact, Pack, judgemental, require, review, uncited

ALERT = {"model": "xgb_gnn", "account": "1:A", "alert_date": date(2022, 9, 10), "score": 0.9315,
         "tier": "red",
         "evidence_ids": ["feat:1:A:2022-09-10", "feat:1:A:2022-09-10#cnt_24h"]}  # fmt: skip
FEAT = dict(cnt_out_day=12, sum_out_day=48000.0, cnt_in_day=1, sum_in_day=50000.0,
            n_counterparties_day=9, cnt_non_usd_day=0, cnt_24h=13, sum_24h=98000.0,
            cnt_under_threshold_24h=3, rapid_out_ratio_2h=0.9)  # fmt: skip


def test_alert_facts_have_alert_features_and_contributions():
    facts = tools.alert_facts(ALERT, FEAT)
    assert [f.id for f in facts] == [
        "alert:1:A:2022-09-10", "feat:1:A:2022-09-10", "feat:1:A:2022-09-10#cnt_24h"
    ]  # fmt: skip
    assert "0.931" in facts[0].text and "🔴" in facts[0].text
    assert "보낸 12건 48,000달러" in facts[1].text and "비율 0.90" in facts[1].text


def test_pattern_facts_one_per_rule_or_none_and_factual():
    ids = ["rule:FAN_OUT:1:A:2022-09-10", "rule:CYCLE:1:A:2022-09-10", "tx:10", "tx:11"]
    facts = tools.pattern_facts("1:A", date(2022, 9, 10), ids)
    assert [f.id for f in facts] == ["rule:CYCLE:1:A:2022-09-10", "rule:FAN_OUT:1:A:2022-09-10"]
    assert "8개 이상 계좌로 송금" in facts[1].text and "거래 2건" in facts[1].text
    assert all(judgemental(f.text + ".") == [] for f in facts)
    none = tools.pattern_facts("1:A", date(2022, 9, 10), [])
    assert none[0].id == "acct:1:A" and "걸린 것 없음" in none[0].text


def test_neighbor_facts_dedupe_accounts_and_never_empty():
    rows = [
        {"tx_id": "10", "ts": datetime(2022, 9, 10, 14, 2), "from_id": "1:A", "to_id": "1:B",
         "amount": 9800.0, "currency": "US Dollar", "nb": "1:B", "bank": "1", "kind": "individual",
         "pagerank": 0.2},
        {"tx_id": "11", "ts": datetime(2022, 9, 10, 15, 0), "from_id": "1:B", "to_id": "1:A",
         "amount": 500.0, "currency": "Euro", "nb": "1:B", "bank": "1", "kind": "individual",
         "pagerank": 0.2},
    ]  # fmt: skip
    facts = tools.neighbor_facts("1:A", rows)
    assert [f.id for f in facts] == ["tx:10", "acct:1:B", "tx:11"]
    self_tx = {**rows[0], "to_id": "1:A", "nb": "1:A"}  # 자기 송금: tx는 남고 acct:1:A는 안 만든다
    assert [f.id for f in tools.neighbor_facts("1:A", [self_tx])] == ["tx:10"]
    assert facts[0].text == "09/10 14:02 1:A→1:B 9,800 US Dollar"
    assert tools.neighbor_facts("1:A", [])[0].text == "거래 그래프에 이웃 없음"


def test_sanction_facts_match_and_no_match():
    owner = {
        "id": "C1",
        "name": "Jane Doe",
        "dob": date(1962, 11, 11),
        "nationality": "ru",
        "kind": "individual",
    }
    hit = [{"entity_id": "Q1", "name": "Jane Doe", "kind": "name"}]
    ent = [{"entity_id": "Q1", "schema": "Person", "birth_date": "1962", "nationality": "us"}]
    f = tools.sanction_facts("1:A", owner, hit, ent)[0]
    assert f.id == "sanction:Q1" and "생년 일치" in f.text and "국적 불일치" in f.text
    none = tools.probable_facts("1:A", owner, [])[0]
    assert none.id == "acct:1:A" and "완전 일치 없음, 확률 매치 없음" in none.text
    match = {"sanction_id": "Q2", "sanction_name": "Jane Doe", "customer_name": "Jan Doe"}
    match |= {"probability": 0.93, "explanation": "이름 유사도 0.95 이상 +12.1, 생년 다름 -1"}
    prob = tools.probable_facts("1:A", owner, [match])[0]
    assert prob.id == "sanction:Q2" and "확률 0.93: 이름 유사도" in prob.text
    assert judgemental(prob.text + ".") == []
    assert tools.name_variants(" jane   doe ") == ["JANE DOE", "Jane Doe", "jane doe"]


def test_guard_readonly_rejects_writes():
    assert tools.guard_readonly(" MATCH (a) RETURN a; ") == "MATCH (a) RETURN a"
    for bad in [
        "CREATE (a)",
        "MATCH (a) SET a.x = 1",
        "MATCH (a) DETACH DELETE a",
        "CALL db.labels()",
    ]:
        with pytest.raises(ValueError):
            tools.guard_readonly(bad)
    facts = tools.cypher_facts("MATCH (a) RETURN a.id", [{"a.id": "1:A"}, {"a.id": "1:B"}])
    assert [f.id.rsplit(":", 1)[1] for f in facts] == ["1", "2"] and '"1:A"' in facts[0].text
    assert tools.cypher_facts("MATCH (a) RETURN a", [])[0].text == "결과 0행"


def test_uncited_finds_missing_and_unknown_ids():
    known = {"alert:1:A:2022-09-10", "tx:10"}
    assert uncited("점수 0.93 [alert:1:A:2022-09-10]. 9,800달러 송금 [tx:10].", known) == []
    problems = uncited("점수 0.93. 송금 [tx:99].", known)
    assert problems == ["1번째 문장 인용 없음: 점수 0.93.", "2번째 문장 모르는 id [tx:99]"]
    assert uncited("", known) == ["본문이 비었다"]


def test_judgemental_flags_evaluative_words_only():
    assert judgemental("비율이 0.50로 기록되었다 [feat:1]. 12,530달러를 보냈다 [tx:1].") == []
    got = judgemental("비율이 0.50로 높게 기록되었다 [feat:1]. 의심스러운 급격한 송금이다 [tx:1].")
    assert got == [
        "1번째 문장 평가어 '높게': 숫자·사실만 적는다",
        "2번째 문장 평가어 '급격', '의심': 숫자·사실만 적는다",
    ]
    assert (
        judgemental("9,000달러 이상 송금 3건 [feat:1].") == []
    )  # '이상'은 금액 범위라 잡지 않는다
    assert review("높다.", {"tx:1"}) == [
        "1번째 문장 인용 없음: 높다.",
        "1번째 문장 평가어 '높다': 숫자·사실만 적는다",
    ]


def test_draft_table_requires_citations_and_is_deterministic():
    body = "점수 0.93 [alert:1:A:2022-09-10]. 9,800달러 송금 [tx:10]."
    t = tools.draft_table("1:A", date(2022, 9, 10), body, ["tx:10", "alert:1:A:2022-09-10"])
    again = tools.draft_table("1:A", date(2022, 9, 10), body, ["tx:10", "alert:1:A:2022-09-10"])
    assert t["draft_id"][0] == again["draft_id"][0] and t["status"][0].as_py() == "draft"
    assert t.schema == tools.STR_DRAFTS
    with pytest.raises(ValueError, match="초안 거부"):
        tools.draft_table("1:A", date(2022, 9, 10), "인용 없는 문장.", ["tx:10"])
    with pytest.raises(ValueError, match="평가어 '높은'"):
        tools.draft_table("1:A", date(2022, 9, 10), "높은 금액을 보냈다 [tx:10].", ["tx:10"])


def test_pack_and_require():
    pack = Pack([Fact("a:1", "x", "")]).add([Fact("b:2", "y", "")])
    assert pack.evidence_ids == ["a:1", "b:2"] and pack.to_dict()["facts"][0]["id"] == "a:1"
    with pytest.raises(ValueError, match="근거가 비었다"):
        require([], "t")
    with pytest.raises(ValueError):
        tools._ident("1:A' OR 1=1")
