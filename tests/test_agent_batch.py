"""STR 지표 일괄 측정(ADR 0009 3항): 고르기·한 건 재기·이어 하기·더하기. 장난감 데이터."""

from datetime import date

import pyarrow as pa

from aml_kg.agent import batch
from aml_kg.agent.facts import Fact


def _alerts() -> pa.Table:
    tiers = ["red"] * 6 + ["yellow"] * 6 + ["green"] * 6
    return pa.table(
        {
            "account": [f"1:A{i:02d}" for i in range(18)],
            "alert_date": pa.array([date(2022, 9, 10)] * 18, pa.date32()),
            "tier": tiers,
        }
    )


def test_pick_takes_half_from_each_tier_never_green_and_repeats():
    got = batch.pick(_alerts(), 4)
    assert [t for *_, t in got] == ["red", "red", "yellow", "yellow"]
    assert got == batch.pick(_alerts(), 4)  # 시드 고정: 같은 경보
    assert all(d == "2022-09-10" for _, d, _ in got)
    assert len(batch.pick(_alerts(), 20)) == 12  # 구간에 6건뿐이면 있는 만큼


def test_measure_counts_three_ratios_and_append_load_summarize(tmp_path):
    facts = [
        Fact("tx:1", "tx", "계좌가 12,530달러를 보냈다"),
        Fact("tx:2", "tx", "777유로를 받았다"),
    ]

    def draft(fs: list[Fact]) -> str:  # 근거가 줄면 그 숫자를 쓰지 않는 정직한 초안
        ids = {f.id for f in fs}
        a = "계좌는 12,530달러를 보냈다 [tx:1]." if "tx:1" in ids else ""
        b = "999유로를 받았다 [tx:2]." if "tx:2" in ids else ""
        return f"{a} {b}".strip()

    row = batch.measure(facts, draft, counterfactual=True)
    assert row["validity"] == [2, 2] and row["support"] == [1, 2]  # 999는 근거에 없다
    assert row["counterfactual"] == [2, 2] and len(row["unsupported"]) == 1
    path = tmp_path / "out" / "m.jsonl"
    batch.append({"account": "1:A", "date": "2022-09-10", "tier": "red", **row}, path)
    plain = batch.measure(facts, draft, counterfactual=False)
    batch.append({"account": "1:B", "date": "2022-09-10", "tier": "yellow", **plain}, path)
    rows = batch.load(path)
    assert len(rows) == 2 and "counterfactual" not in rows[1] and batch.load(tmp_path / "x") == []
    s = batch.summarize(rows)
    assert (s["전체"]["support"].hit, s["전체"]["support"].total) == (2, 4)
    assert s["red"]["counterfactual"].total == 2 and s["yellow"]["counterfactual"].total == 0
