"""규칙 Cypher의 모양 함수(집계·점수·경보 표)를 가짜 적중으로 확인. Neo4j 없음."""

import re
from datetime import date

import pytest

from aml_kg.detect import rules
from aml_kg.detect.rules import Hit

DAY = date(2022, 9, 9)
HITS = [
    Hit("FAN_OUT", "1:A", DAY, ("10", "11", "12")),
    Hit("CYCLE", "1:A", DAY, ("10", "20", "30")),  # 같은 키, 다른 규칙 → 합쳐진다
    Hit("CYCLE", "1:A", DAY, ("30", "20", "10")),  # 같은 순환, 다른 시작점 → 한 번
    Hit("FAN_IN", "2:B", date(2022, 9, 10), ("40",)),
]


def test_queries_are_read_only_and_parameterized():
    for q in rules.RULES.values():
        assert q.startswith("MATCH") and "localdatetime($start)" in q and "$limit" in q
        assert "datetime($start)" not in q.replace("localdatetime", "")
        assert not re.search(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|DROP)\b", q)
    assert "{2,5} (a)" in rules.CYCLE  # 첫 간선 + 2~5 = 3~6단계
    assert "r.ts <= deadline AND NOT y.id IN $hubs" in rules.CYCLE  # 단계마다 가지치기·허브 제외
    assert rules.HUBS.startswith("MATCH") and "$cap" in rules.HUBS
    assert "b.id > a.id" in rules.CYCLE and "y.id >= a.id" in rules.CYCLE  # 시작점 고정
    assert "collect(DISTINCT x.tx_id)" in rules.CYCLE  # (계좌, 날짜)로 합쳐 내보냄


def test_aggregate_merges_rules_and_dedupes_tx():
    agg = rules.aggregate(HITS)
    assert set(agg) == {("1:A", DAY), ("2:B", date(2022, 9, 10))}
    assert agg[("1:A", DAY)] == ({"FAN_OUT", "CYCLE"}, {"10", "11", "12", "20", "30"})


def test_score_puts_more_rules_first_then_more_tx():
    assert rules.score({"A", "B"}, {"1"}) > rules.score({"A"}, set(str(i) for i in range(500)))
    assert rules.score({"A"}, {"1", "2"}) > rules.score({"A"}, {"1"})


def test_alerts_table_has_rule_and_tx_evidence():
    t = rules.alerts(HITS, snapshot_id=7)
    row = t.to_pylist()[0]
    assert row["model"] == "rules" and row["account"] == "1:A" and row["tier"] is None
    assert row["evidence_ids"][:2] == ["rule:CYCLE:1:A:2022-09-09", "rule:FAN_OUT:1:A:2022-09-09"]
    assert "tx:30" in row["evidence_ids"] and row["snapshot_id"] == 7


def test_alerts_refuses_empty():
    with pytest.raises(ValueError, match="없다"):
        rules.alerts([], 0)


def test_params_limit_zero_means_no_limit():
    assert rules.params(0)["limit"] == rules.NO_LIMIT and rules.params(10)["limit"] == 10
    assert rules.params(0, ["1:A"])["hubs"] == ["1:A"] and rules.params()["hubs"] == []
    assert rules.params(10, [], 20)["offset"] == 20 and "SKIP $offset" in rules.CYCLE


def test_offsets_cover_all_accounts():
    assert rules.offsets(25_000) == [0, 10_000, 20_000] and rules.offsets(0) == []


def test_checkpoint_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "CHECKPOINT", tmp_path / "cycle.jsonl")
    assert rules.load_checkpoint() == (set(), [])
    rules.save_chunk(0, [HITS[1]])
    rules.save_chunk(10_000, [])
    done, hits = rules.load_checkpoint()
    assert done == {0, 10_000} and hits == [HITS[1]]
