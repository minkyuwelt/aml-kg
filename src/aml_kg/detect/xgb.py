"""XGBoost 기준선. 학습 = 평가 시작 전 행, 점수 = 평가 기간 행. 결과는 aml.alerts(model별 덮어쓰기).

seed만 다른 모델 SEEDS개를 학습해 점수를 평균한다(ADR 0030). 하나면 seed에 따라 🟢가 14%p 움직인다.

근거 ID: 행 자체(feat:<계좌>:<날짜>)와 점수를 가장 올린 특징 3개(…#<열>). 비면 예외.
구간(tier)은 8단계가 채운다(지금은 null). snapshot_id는 거래 표의 현재 스냅샷.
"""

import warnings

import numpy as np
import pyarrow as pa
import xgboost as xgb

from aml_kg import lake
from aml_kg.detect.data import Matrix

PARAMS = {
    "n_estimators": 300, "max_depth": 6, "learning_rate": 0.1, "subsample": 0.8,
    "colsample_bytree": 0.8, "eval_metric": "aucpr", "random_state": 0, "n_jobs": 0,
}  # fmt: skip
TOP_K = 3
# 평균하는 모델 수. 센 값(ADR 0030): seed 30개를 K개씩 묶어 🟢 폭이 3%p 이하·놓침 0인 가장 작은 K
# (1개 13.6%p, 3개 5.7%p, 5개 2.4%p. docs/runs/2026-12-30-seed-average-mac.md)
SEEDS = 5
Models = list[xgb.XGBClassifier]


def fit(x: np.ndarray, y: np.ndarray, params: dict | None = None) -> Models:
    """seed만 다른 모델 SEEDS개(random_state, +1, …). params는 PARAMS를 덮는다(ADR 0021).

    라벨 1이 극히 적어 scale_pos_weight = 0의 수 / 1의 수.
    """
    pos = int(y.sum())
    if pos == 0:
        raise SystemExit("학습 기간에 라벨 1이 없다")
    conf = {**PARAMS, **(params or {}), "scale_pos_weight": (len(y) - pos) / pos}
    seeds = range(conf["random_state"], conf["random_state"] + SEEDS)
    return [xgb.XGBClassifier(**{**conf, "random_state": s}).fit(x, y) for s in seeds]


def score(models: Models, x: np.ndarray) -> np.ndarray:
    """행마다 모델들의 점수(라벨 1 확률) 평균."""
    return np.mean([m.predict_proba(x)[:, 1] for m in models], axis=0, dtype=np.float64)


def contribs(models: Models, x: np.ndarray) -> np.ndarray:
    """행 × (열 + bias) 기여도의 모델 평균. 근거 ID의 상위 열을 고르는 데만 쓴다."""
    d = xgb.DMatrix(x)
    return np.mean([m.get_booster().predict(d, pred_contribs=True) for m in models], axis=0)


def evidence(keys: pa.Table, contribs: np.ndarray, columns: tuple[str, ...]) -> list[list[str]]:
    """행마다 근거 ID 목록: 행 자체 + 기여도 상위 TOP_K 열. 항상 1개 이상."""
    out = []
    top = np.argsort(-contribs[:, : len(columns)], axis=1)[:, :TOP_K]
    for account, day, idx in zip(
        keys["account"].to_pylist(), keys["day"].to_pylist(), top, strict=True
    ):
        base = f"feat:{account}:{day}"
        out.append([base] + [f"{base}#{columns[i]}" for i in idx])
    if any(not e for e in out):
        raise ValueError("근거 ID가 빈 경보가 있다")
    return out


def alerts(models: Models, m: Matrix, name: str, snapshot_id: int) -> pa.Table:
    """평가 기간 행의 점수·근거 → alerts 표 모양."""
    return mean_alerts([(models, m)], name, snapshot_id)


def mean_alerts(parts: list[tuple[Models, Matrix]], name: str, snapshot_id: int) -> pa.Table:
    """(모델들, 행렬) 여러 벌의 점수·기여도를 평균한 alerts 표. 행과 열 이름은 벌마다 같아야 한다.

    xgb_gnn은 GNN seed마다 한 벌이다(ADR 0031).
    """
    m = parts[0][1]
    sel = m.is_eval
    keys = m.keys.filter(pa.array(sel))
    n = keys.num_rows
    mean_score = np.mean([score(models, p.x[sel]) for models, p in parts], axis=0)
    mean_contribs = np.mean([contribs(models, p.x[sel]) for models, p in parts], axis=0)
    return pa.table(
        {
            "model": pa.array([name] * n, pa.string()),
            "account": keys["account"],
            "alert_date": keys["day"],
            "score": pa.array(mean_score, pa.float64()),
            "tier": pa.array([None] * n, pa.string()),
            "evidence_ids": pa.array(
                evidence(keys, mean_contribs, m.columns), pa.list_(pa.string())
            ),
            "snapshot_id": pa.array([snapshot_id] * n, pa.int64()),
        }
    )


def importance(models: Models, columns: tuple[str, ...]) -> dict[str, float]:
    """gain 기준 중요도의 모델 평균(안 쓴 모델은 0), 큰 순."""
    named = dict.fromkeys(columns, 0.0)
    for m in models:
        for k, v in m.get_booster().get_score(importance_type="gain").items():
            named[columns[int(k[1:])]] += v / len(models)
    return {k: v for k, v in sorted(named.items(), key=lambda kv: -kv[1]) if v}


def publish(table: pa.Table, name: str) -> str:
    """aml.alerts에서 이 모델 행만 덮어쓴다."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 첫 쓰기면 pyiceberg가 "지울 행 없음" 경고를 낸다
        return lake.overwrite(lake.catalog(), "aml", "alerts", table, where=f"model = '{name}'")


def tx_snapshot_id() -> int:
    snap = lake.catalog().load_table(("aml", "transactions")).current_snapshot()
    return snap.snapshot_id if snap else 0
