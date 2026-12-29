"""XGBoost 기준선. 학습 = 평가 시작 전 행, 점수 = 평가 기간 행. 결과는 aml.alerts(model별 덮어쓰기).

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


def fit(x: np.ndarray, y: np.ndarray, params: dict | None = None) -> xgb.XGBClassifier:
    """라벨 1이 극히 적어 scale_pos_weight = 0의 수 / 1의 수. params는 PARAMS를 덮는다(ADR 0021)."""
    pos = int(y.sum())
    if pos == 0:
        raise SystemExit("학습 기간에 라벨 1이 없다")
    conf = {**PARAMS, **(params or {})}
    model = xgb.XGBClassifier(**conf, scale_pos_weight=(len(y) - pos) / pos)
    model.fit(x, y)
    return model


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


def alerts(model, m: Matrix, name: str, snapshot_id: int) -> pa.Table:
    """평가 기간 행의 점수·근거 → alerts 표 모양."""
    sel = m.is_eval
    x, keys = m.x[sel], m.keys.filter(pa.array(sel))
    score = model.predict_proba(x)[:, 1]
    contribs = model.get_booster().predict(xgb.DMatrix(x), pred_contribs=True)
    n = keys.num_rows
    return pa.table(
        {
            "model": pa.array([name] * n, pa.string()),
            "account": keys["account"],
            "alert_date": keys["day"],
            "score": pa.array(score, pa.float64()),
            "tier": pa.array([None] * n, pa.string()),
            "evidence_ids": pa.array(evidence(keys, contribs, m.columns), pa.list_(pa.string())),
            "snapshot_id": pa.array([snapshot_id] * n, pa.int64()),
        }
    )


def importance(model, columns: tuple[str, ...]) -> dict[str, float]:
    """gain 기준 중요도, 큰 순."""
    gain = model.get_booster().get_score(importance_type="gain")
    named = {columns[int(k[1:])]: v for k, v in gain.items()}
    return dict(sorted(named.items(), key=lambda kv: -kv[1]))


def publish(table: pa.Table, name: str) -> str:
    """aml.alerts에서 이 모델 행만 덮어쓴다."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # 첫 쓰기면 pyiceberg가 "지울 행 없음" 경고를 낸다
        return lake.overwrite(lake.catalog(), "aml", "alerts", table, where=f"model = '{name}'")


def tx_snapshot_id() -> int:
    snap = lake.catalog().load_table(("aml", "transactions")).current_snapshot()
    return snap.snapshot_id if snap else 0
