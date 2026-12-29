"""고른 에폭 채점(ADR 0023 6항): 임베딩 붙이기, 재현, 채점이 손으로 센 값과 같은지, 채택 규칙."""

from datetime import date

import numpy as np
import pyarrow as pa
import pytest

torch = pytest.importorskip("torch")
from test_detect_gnn import toy  # noqa: E402

from aml_kg.detect import gnn, stop_eval, tiers  # noqa: E402
from aml_kg.detect.data import GNN_COLUMNS, Matrix  # noqa: E402
from aml_kg.eval.split import Split  # noqa: E402


def alerts(scores: list[float]) -> pa.Table:
    # 보정 기간(09-08~11) 3건, 확인 기간(09-12~) 2건
    days = [date(2022, 9, d) for d in (8, 9, 10, 12, 13)]
    return pa.table(
        {
            "model": ["m"] * 5,
            "account": ["1:A", "1:B", "1:C", "1:D", "1:E"],
            "alert_date": pa.array(days, pa.date32()),
            "score": scores,
            "tier": pa.array([None] * 5, pa.string()),
        }
    )


def exam(second: list[float]) -> stop_eval.Exam:
    # 사건 1: 1:A 09-08 · 사건 2: 1:B 09-09 (보정) · 사건 3: 1:D 09-12 (확인). 1:C·1:E는 정상
    days = pa.table(
        {
            "pattern_id": pa.array([1, 2, 3], pa.int32()),
            "account": ["1:A", "1:B", "1:D"],
            "day": pa.array([date(2022, 9, d) for d in (8, 9, 12)], pa.date32()),
        }
    )
    patterns = pa.table(
        {
            "pattern_id": pa.array([1, 2, 3], pa.int32()),
            "pattern_type": ["CYCLE"] * 3,
            "n_train": [0, 0, 0],
            "n_eval": [1, 1, 1],
            "in_eval": [True] * 3,
            "straddles": [False] * 3,
        }
    )
    split = Split(train_tx=0, eval_tx=5, train_laundering=0, eval_laundering=1, patterns=patterns)
    return stop_eval.Exam(alerts(second), days, split, budget=1)


def test_attach_joins_by_account_and_leaves_unknown_accounts_missing():
    keys = pa.table({"account": ["b", "zz", "a"], "day": [date(2022, 9, 8)] * 3})
    m = Matrix(keys, np.ones((3, 2)), ("p", "q"))
    out = np.arange(2 * len(GNN_COLUMNS), dtype=np.float32).reshape(2, -1)
    got = stop_eval.attach(m, ["a", "b"], out)
    assert got.columns == ("p", "q", *GNN_COLUMNS) and got.x.shape == (3, 2 + len(GNN_COLUMNS))
    assert (got.x[0, 2:] == out[1]).all() and (got.x[2, 2:] == out[0]).all()
    assert np.isnan(got.x[1, 2:]).all() and (got.x[:, :2] == 1).all()


def test_embed_fixed_is_reproducible_per_seed():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    _, a = stop_eval.embed_fixed(g, 0, 5)
    _, b = stop_eval.embed_fixed(g, 0, 5)
    _, c = stop_eval.embed_fixed(g, 1, 5)
    assert np.array_equal(a, b) and not np.array_equal(a, c)
    assert a.shape == (len(ids), len(GNN_COLUMNS))


def test_score_matches_hand_count():
    # 예산 2건(세탁 1 × 2배): 상위 0.9(1:A)·0.8(1:D) → 사건 1·3 적중, 사건 2(0.3)는 놓침
    # GREEN = 보정 사건 최고 점수의 최솟값 0.3 × (1 - MARGIN) → 그 아래는 1:C(0.1)·1:E(0.2), 🟢 2/5
    r = stop_eval.score(alerts([0.9, 0.3, 0.1, 0.8, 0.2]), exam([0.0] * 5))
    assert (r["hit"], r["events"], r["missed"]) == (2, 3, 0)
    assert r["green"] == 2 / 5 and r["green_bound"] == pytest.approx(0.3 * (1 - tiers.MARGIN))


def test_score_judges_green_by_the_higher_of_two_models():
    # 둘째 모델이 1:C를 0.5로 보면 1:C는 green이 아니다(ADR 0022) → 🟢 1/5
    r = stop_eval.score(alerts([0.9, 0.3, 0.1, 0.8, 0.2]), exam([0.0, 0.0, 0.5, 0.0, 0.0]))
    assert r["green"] == 1 / 5


def test_score_green_is_zero_when_a_check_period_event_is_all_green():
    # 확인 기간 사건 3(1:D)이 0.05로 GREEN 아래 → 🟢를 켤 수 없다
    r = stop_eval.score(alerts([0.9, 0.3, 0.1, 0.05, 0.2]), exam([0.0] * 5))
    assert r["missed"] == 1 and r["green"] == 0.0


def test_adopt_needs_both_not_worse_and_one_strictly_better():
    now = {"hit": 93, "green": 0.761}
    assert stop_eval.adopt(now, {"hit": 93, "green": 0.80})
    assert stop_eval.adopt(now, {"hit": 95, "green": 0.761})
    assert not stop_eval.adopt(now, {"hit": 93, "green": 0.761})
    assert not stop_eval.adopt(now, {"hit": 99, "green": 0.70})
    assert not stop_eval.adopt(now, {"hit": 92, "green": 0.90})


def test_matches_record_rejects_a_different_baseline():
    assert stop_eval.matches_record({"hit": 99, "green": 0.7268})
    assert not stop_eval.matches_record({"hit": 98, "green": 0.7268})
    assert not stop_eval.matches_record({"hit": 99, "green": 0.58})
