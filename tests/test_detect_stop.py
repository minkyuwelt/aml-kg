"""GNN 멈출 에폭 세기(ADR 0023): 검증 계좌 나누기, 곡선, 지금 규칙의 에폭, 고르기."""

from datetime import date

import pyarrow as pa
import pytest

torch = pytest.importorskip("torch")
from test_detect_gnn import toy  # noqa: E402

from aml_kg.detect import gnn, stop  # noqa: E402


def laundering():
    # s0은 경계(9/4) 앞, s1은 앞뒤 모두(학습 쪽), s2는 뒤에만(검증), n0은 평가 기간(읽지 않는다)
    rows = [("s0", 2), ("s1", 3), ("s1", 5), ("s2", 5), ("n0", 9)]
    return pa.table({"account": [a for a, _ in rows], "day": [date(2022, 9, d) for _, d in rows]})


def test_valid_positives_are_accounts_first_seen_after_boundary():
    assert stop.valid_positives(laundering(), date(2022, 9, 4)) == {"s2"}


def test_holdout_takes_negatives_at_the_same_share():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    valid = stop.holdout(g, {"s2"})
    y = g.y == 1
    assert int((valid & y).sum()) == 1 and valid[ids.index("s2")]
    assert int((valid & ~y).sum()) == round(int((~y).sum()) / 3)
    assert torch.equal(valid, stop.holdout(g, {"s2"}))  # 고정 난수


def test_holdout_fails_without_positives_on_both_sides():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    with pytest.raises(SystemExit):
        stop.holdout(g, set())
    with pytest.raises(SystemExit):
        stop.holdout(g, positives)


def test_curve_has_one_point_per_epoch_and_repeats_with_the_same_seed():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    valid = stop.holdout(g, {"s2"})
    a, b = stop.curve(g, valid, 0, 8), stop.curve(g, valid, 0, 8)
    assert len(a["loss"]) == len(a["ap"]) == 8 and a == b
    assert all(0 <= v <= 1 for v in a["ap"]) and a["loss"][-1] < a["loss"][0]


def test_loss_epoch_follows_the_current_rule():
    assert stop.loss_epoch([5, 4, 3, 3.1, 3.2, 3.3], patience=3) == 3
    assert stop.loss_epoch([5, 4, 3, 2, 1], patience=3) == 5  # 끝까지 줄면 마지막
    assert stop.loss_epoch([5, 6, 4, 6, 6, 1], patience=2) == 3  # 멈춘 뒤는 보지 않는다


def test_summary_picks_mean_best_epoch_and_compares_with_current_rule():
    curves = [
        {"seed": 0, "loss": [3, 2, 1, 0.5], "ap": [0.2, 0.6, 0.5, 0.1]},
        {"seed": 1, "loss": [3, 2, 1, 0.5], "ap": [0.3, 0.5, 0.7, 0.2]},
    ]
    s = stop.summary(curves)
    assert stop.pick(curves) == s["epochs"] == 3 and s["best_epochs"] == [2, 3]
    assert s["now_epochs"] == [4, 4] and s["now_ap"] == pytest.approx(0.15)
    assert not s["keep"] and not s["at_cap"]
    assert stop.summary([{"seed": 0, "loss": [2, 1], "ap": [0.1, 0.9]}])["at_cap"]


def test_curves_round_trip(tmp_path):
    path = tmp_path / "stop.jsonl"
    stop.save({"seed": 0, "loss": [1.0], "ap": [0.5]}, path)
    assert (
        stop.load(path) == [{"seed": 0, "loss": [1.0], "ap": [0.5]}]
        and stop.load(tmp_path / "x") == []
    )
