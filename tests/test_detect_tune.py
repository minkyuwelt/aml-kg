"""XGBoost 설정 고르기(ADR 0021): 경계 세기·고르기·검증 적중·채택 규칙(장난감 데이터)."""

from datetime import date

import numpy as np
import pyarrow as pa
import pytest

from aml_kg.detect import tune


def d(day: int) -> date:
    return date(2022, 9, day)


def laundering() -> pa.Table:
    # 사건 1: 09-01~02 · 사건 2: 09-03~05 · 사건 3: 09-06 · 사건 4: 09-07~08(평가에 걸침)
    rows = [(1, "A", 1), (1, "B", 2), (2, "C", 3), (2, "D", 5), (3, "E", 6), (4, "F", 7),
            (4, "G", 8), (None, "H", 6)]  # fmt: skip
    return pa.table(
        {
            "pattern_id": pa.array([r[0] for r in rows], pa.int32()),
            "account": [r[1] for r in rows],
            "day": pa.array([d(r[2]) for r in rows], pa.date32()),
        }
    )


def test_event_spans_drop_events_touching_eval_period():
    spans = tune.event_spans(laundering())
    assert sorted(spans["pattern_id"].to_pylist()) == [1, 2, 3]


def test_boundaries_count_both_sides_and_straddling():
    got = {b.day: b for b in tune.boundaries(tune.event_spans(laundering()))}
    assert (got[d(3)].fit_events, got[d(3)].valid_events, got[d(3)].straddling) == (1, 2, 0)
    assert (got[d(6)].fit_events, got[d(6)].valid_events, got[d(6)].straddling) == (2, 1, 0)


def test_pick_boundary_takes_latest_day_with_enough_valid_events(monkeypatch):
    monkeypatch.setattr(tune, "MIN_VALID_EVENTS", 2)
    assert tune.pick_boundary(tune.boundaries(tune.event_spans(laundering()))).day == d(3)
    monkeypatch.setattr(tune, "MIN_VALID_EVENTS", 9)
    with pytest.raises(SystemExit):
        tune.pick_boundary(tune.boundaries(tune.event_spans(laundering())))


def test_hits_count_only_valid_events_inside_budget():
    keys = pa.table(
        {"account": ["C", "E", "H", "Z"], "day": pa.array([d(3), d(6), d(6), d(6)], pa.date32())}
    )
    ids = tune.valid_event_ids(tune.event_spans(laundering()), d(3))
    assert ids == {2, 3}
    score = np.array([0.9, 0.1, 0.8, 0.5])
    assert tune.hits(score, keys, laundering(), ids, 2) == 1  # C(사건 2)와 H(사건 없음)
    assert tune.hits(score, keys, laundering(), ids, 4) == 2


def test_best_keeps_baseline_unless_strictly_more_hits():
    base = {"name": tune.BASELINE, "hit": 30, "aucpr": 0.2}
    same = {"name": "a", "hit": 30, "aucpr": 0.9}
    more = {"name": "b", "hit": 31, "aucpr": 0.1}
    assert tune.best([base, same])["name"] == tune.BASELINE
    assert tune.best([base, same, more])["name"] == "b"


def test_run_trial_and_params_roundtrip(tmp_path):
    rng = np.random.default_rng(0)
    x = rng.random((600, 3))
    y = (x[:, 0] > 0.8).astype(np.int8)
    r = tune.run_trial(tune.GRID[0], (x[:400], y[:400]), (x[400:], y[400:]))
    assert 1 <= r["trees"] <= tune.MAX_TREES and r["aucpr"] > 0.9 and len(r["score"]) == 200
    base = tune.run_trial({}, (x[:400], y[:400]), (x[400:], y[400:]), early_stop=False)
    assert base["trees"] == 300
    path = tmp_path / "params.json"
    tune.save_params({"params": tune.GRID[0], "trees": r["trees"]}, path)
    assert tune.load_params(path) == {**tune.GRID[0], "n_estimators": r["trees"]}
