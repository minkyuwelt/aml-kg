"""탐지 기준선: 라벨 붙이기·도달 불가 사건·근거 ID·중요도 이름(장난감 데이터, 외부 서비스 없음)."""

from datetime import date

import numpy as np
import pyarrow as pa

from aml_kg.detect import labels, xgb


def keys() -> pa.Table:
    return pa.table(
        {
            "account": ["10:A", "10:A", "11:B", "20:C"],
            "day": pa.array([date(2022, 9, 1), date(2022, 9, 2)] * 2, pa.date32()),
        }
    )


def laundering() -> pa.Table:
    # 사건 1: 10:A 09-02(특징 표에 있음) · 사건 2: 30:Z 09-05(없음, 달러 외)
    # 사건 번호 없는 세탁 거래: 11:B 09-02
    return pa.table(
        {
            "pattern_id": pa.array([1, 1, 2, None], pa.int32()),
            "account": ["10:A", "11:X", "30:Z", "11:B"],
            "day": pa.array(
                [date(2022, 9, 2)] * 2 + [date(2022, 9, 5), date(2022, 9, 2)], pa.date32()
            ),
        }
    )


def test_attach_keeps_key_order():
    y = labels.attach(keys(), laundering())
    assert y.tolist() == [0, 1, 0, 0]  # 10:A 09-02만. 11:B는 특징 표 행이 09-01이라 0


def test_unreachable_counts_patterns_without_any_feature_row():
    assert labels.unreachable_patterns(keys(), laundering()) == 1  # 사건 2만. None은 사건이 아니다


def test_evidence_has_row_id_and_top_features():
    k = keys().slice(0, 2)
    contribs = np.array([[0.5, -0.1, 0.3, 0.0], [0.0, 0.0, 0.0, 0.0]])  # 마지막 열은 bias
    cols = ("a", "b", "c")
    ev = xgb.evidence(k, contribs, cols)
    assert ev[0] == ["feat:10:A:2022-09-01", "feat:10:A:2022-09-01#a", "feat:10:A:2022-09-01#c",
                     "feat:10:A:2022-09-01#b"]  # fmt: skip
    assert all(e[0].startswith("feat:") for e in ev)


def test_fit_and_alerts_on_toy_matrix():
    from aml_kg.detect.data import Matrix

    rng = np.random.default_rng(0)
    n = 400
    x = rng.random((n, 2))
    y = (x[:, 0] > 0.8).astype(np.int8)
    days = pa.array([date(2022, 9, 1 + (i % 14)) for i in range(n)], pa.date32())
    m = Matrix(pa.table({"account": [f"1:{i}" for i in range(n)], "day": days}), x, ("f0", "f1"))
    models = xgb.fit(x[~m.is_eval], y[~m.is_eval])
    out = xgb.alerts(models, m, "toy", 7)
    assert [mo.get_params()["random_state"] for mo in models] == list(range(xgb.SEEDS))
    each = [mo.predict_proba(x[m.is_eval])[:, 1] for mo in models]
    assert len({e.tobytes() for e in each}) > 1  # seed가 다르면 점수도 다르다
    assert np.allclose(out["score"].to_numpy(), np.mean(each, axis=0))
    assert out.num_rows == int(m.is_eval.sum()) > 0
    assert set(out.column_names) >= {"model", "account", "alert_date", "score", "evidence_ids"}
    assert all(0 <= s <= 1 for s in out["score"].to_pylist())
    assert list(xgb.importance(models, m.columns))[0] == "f0"


def test_mean_alerts_averages_scores_over_parts():
    from aml_kg.detect.data import Matrix

    rng = np.random.default_rng(1)
    n = 300
    y = (rng.random(n) > 0.8).astype(np.int8)
    days = pa.array([date(2022, 9, 1 + (i % 14)) for i in range(n)], pa.date32())
    keys = pa.table({"account": [f"1:{i}" for i in range(n)], "day": days})
    parts = []
    for _ in range(2):  # GNN seed가 다른 두 벌: 공통 열 f0 + 벌마다 다른 열
        m = Matrix(keys, np.column_stack([y + rng.random(n), rng.random(n)]), ("f0", "g"))
        parts.append((xgb.fit(m.x[~m.is_eval], y[~m.is_eval]), m))
    each = [xgb.alerts(models, m, "toy", 7)["score"].to_numpy() for models, m in parts]
    out = xgb.mean_alerts(parts, "toy", 7)
    assert not np.allclose(each[0], each[1])
    assert np.allclose(out["score"].to_numpy(), np.mean(each, axis=0))
    assert all(e[0].startswith("feat:") and len(e) == 3 for e in out["evidence_ids"].to_pylist())
