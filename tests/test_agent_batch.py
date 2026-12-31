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
    assert row["counterfactual"] == [2, 2] and row["unsupported"][0][0] == "999"
    path = tmp_path / "out" / "m.jsonl"
    batch.append({"account": "1:A", "date": "2022-09-10", "tier": "red", **row}, path)
    plain = batch.measure(facts, draft, counterfactual=False)
    batch.append({"account": "1:B", "date": "2022-09-10", "tier": "yellow", **plain}, path)
    rows = batch.load(path)
    assert len(rows) == 2 and "counterfactual" not in rows[1] and batch.load(tmp_path / "x") == []
    s = batch.summarize(rows)
    assert (s["전체"]["support"].hit, s["전체"]["support"].total) == (2, 4)
    assert s["red"]["counterfactual"].total == 2 and s["yellow"]["counterfactual"].total == 0


def test_result_path_names_one_file_per_served_model():
    p = batch.result_path("/Users/x/models/Qwen_Qwen3.5-9B-Q4_K_M.gguf")
    assert p.name == "Qwen_Qwen3.5-9B-Q4_K_M.jsonl"
    assert batch.result_path("bartowski/gemma-4-12B-it-GGUF:Q4_K_M", "r2").name == (
        "gemma-4-12B-it-GGUF_Q4_K_M.r2.jsonl"
    )


def test_compare_gives_one_row_per_file_and_flags_different_alerts(tmp_path):
    row = {"body": "가 [tx:1].", "seconds": 4.0, "numbers": 2, "tier": "red", "date": "2022-09-10"}
    row |= {"validity": [1, 1], "support": [1, 2], "unsupported": []}
    for name, accounts in (("a", ["1:A", "1:B"]), ("b", ["1:A", "1:B"]), ("c", ["1:A"])):
        for acc in accounts:
            batch.append({"model": name, "account": acc, **row}, tmp_path / f"{name}.jsonl")
    got = {r["name"]: r for r in batch.compare(tmp_path)}
    assert got["a"]["alerts"] == 2 and got["a"]["support"].total == 4 and got["a"]["seconds"] == 4
    assert got["a"]["sentences"] == 2 and got["a"]["empty"] == 0
    assert not got["a"]["same_alerts"] and got["c"]["same_alerts"]  # 공통은 1:A뿐
    (tmp_path / "c.jsonl").unlink()
    assert all(r["same_alerts"] for r in batch.compare(tmp_path))
    assert batch.compare(tmp_path / "none") == []


def test_rescore_recounts_from_saved_draft_and_keeps_counterfactual(tmp_path):
    facts = [Fact("feat:1:ABCDEF0:2022-09-08", "features", "1건 552달러")]
    row = batch.measure(
        facts, lambda fs: "09월 08일 1건 552달러 [feat:1:ABCDEF0:2022-09-08].", False
    )
    stale = row | {"support": [0, 1], "unsupported": [["8, 9", "x"]], "counterfactual": [1, 1]}
    path = tmp_path / "m.jsonl"
    batch.append({"account": "1:ABCDEF0", "date": "2022-09-08", "tier": "red", **stale}, path)
    assert batch.rescore(path) == 1 and batch.rescore(path) == 0
    got = batch.load(path)[0]
    assert got["support"] == [1, 1] and got["unsupported"] == [] and got["counterfactual"] == [1, 1]
    assert got["seconds"] == row["seconds"] and not path.with_suffix(".tmp").exists()
