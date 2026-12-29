"""XGBoost 설정값 고르기(ADR 0021). 학습 기간 안에서만: 앞쪽으로 배우고 뒤쪽(검증)으로 고른다.

평가 기간(EVAL_START~)은 읽지 않는다. 검증 채점은 주 지표와 같은 꼴: 검증 (계좌, 날짜) 점수 상위
예산(검증 세탁 거래 수 × MAIN_BUDGET) 안에 사건의 세탁 거래가 하나라도 있으면 적중(ADR 0009).
경계 날짜는 사건 수를 센 뒤 규칙(pick_boundary)이 정한다. 후보 격자·규칙은 결과를 보기 전에 고정.
"""

import json
from dataclasses import dataclass
from datetime import date
from itertools import product
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import xgboost as xgb
from sklearn.metrics import average_precision_score

from aml_kg.detect.xgb import PARAMS
from aml_kg.eval.hit_rate import hit_patterns
from aml_kg.eval.split import EVAL_START

GRID = [
    {"max_depth": d, "learning_rate": lr, "min_child_weight": w}
    for d, lr, w in product((4, 6, 8), (0.05, 0.1), (1, 5))
]
MAX_TREES = 1000  # 나무 수는 격자에 넣지 않고 조기 종료가 정한다
PATIENCE = 50  # 검증 aucpr이 이만큼 연속으로 안 오르면 멈춘다
MIN_VALID_EVENTS = 40  # 검증 사건이 이보다 적으면 적중 한 건이 2.5%p를 넘어 고르기에 쓸 수 없다
TRIALS = Path("data/detect/tune.jsonl")
PARAMS_PATH = Path("data/detect/params.json")
BASELINE = "지금"


@dataclass(frozen=True)
class Boundary:
    day: date
    fit_events: int  # 전부 경계 앞
    valid_events: int  # 전부 경계부터 평가 시작 전
    straddling: int  # 경계를 걸침(검증 채점에서 뺀다, ADR 0009 4항과 같은 이유)


def label(params: dict) -> str:
    """표·체크포인트에 쓰는 설정 이름."""
    return "깊이 {max_depth} · 학습률 {learning_rate} · 잎 최소 {min_child_weight}".format(**params)


def event_spans(laundering: pa.Table) -> pa.Table:
    """학습 기간에 끝난 사건마다 (pattern_id, 첫 날, 끝 날). 평가 기간에 걸친 사건은 뺀다."""
    rows = laundering.filter(pc.is_valid(laundering["pattern_id"]))
    spans = rows.group_by("pattern_id").aggregate([("day", "min"), ("day", "max")])
    return spans.filter(pc.less(spans["day_max"], pa.scalar(EVAL_START.date(), pa.date32())))


def boundaries(spans: pa.Table) -> list[Boundary]:
    """사건이 있는 날짜마다, 그날을 검증 시작으로 잡으면 양쪽에 사건이 몇 개 떨어지는지."""
    first, last = spans["day_min"].to_pylist(), spans["day_max"].to_pylist()
    return [
        Boundary(
            d,
            sum(e < d for e in last),
            sum(s >= d for s in first),
            sum(s < d <= e for s, e in zip(first, last, strict=True)),
        )
        for d in sorted(set(first))[1:]
    ]


def pick_boundary(candidates: list[Boundary]) -> Boundary:
    """검증 사건이 MIN_VALID_EVENTS 이상인 가장 늦은 날. 학습 쪽을 가장 많이 남긴다."""
    ok = [b for b in candidates if b.valid_events >= MIN_VALID_EVENTS]
    if not ok:
        raise SystemExit(f"검증 사건 {MIN_VALID_EVENTS}개 이상인 경계가 없다")
    return ok[-1]


def valid_event_ids(spans: pa.Table, boundary: date) -> set[int]:
    sel = pc.greater_equal(spans["day_min"], pa.scalar(boundary, pa.date32()))
    return set(spans.filter(sel)["pattern_id"].to_pylist())


def hits(score: np.ndarray, keys: pa.Table, laundering: pa.Table, ids: set[int], n: int) -> int:
    """검증 행 점수 상위 n건이 잡은 검증 사건 수."""
    top = np.argsort(-score, kind="stable")[:n]
    selected = keys.take(pa.array(top)).rename_columns(["account", "alert_date"])
    return len(hit_patterns(selected, laundering) & ids)


def run_trial(params: dict, fit: tuple, valid: tuple, early_stop: bool = True) -> dict:
    """설정 하나로 앞쪽 학습 → 검증 점수. 돌려주는 것: 쓴 나무 수, 검증 aucpr, 검증 점수 배열."""
    (xf, yf), (xv, yv) = fit, valid
    pos = int(yf.sum())
    if pos == 0:
        raise SystemExit("경계 앞에 라벨 1이 없다")
    conf = {**PARAMS, **params, "scale_pos_weight": (len(yf) - pos) / pos}
    if early_stop:
        conf |= {"n_estimators": MAX_TREES, "early_stopping_rounds": PATIENCE}
    model = xgb.XGBClassifier(**conf)
    model.fit(xf, yf, eval_set=[(xv, yv)], verbose=False)
    score = model.predict_proba(xv)[:, 1]  # 조기 종료면 가장 좋았던 나무 수까지만 쓴다
    trees = model.best_iteration + 1 if early_stop else conf["n_estimators"]
    return {"trees": trees, "aucpr": float(average_precision_score(yv, score)), "score": score}


def best(trials: list[dict]) -> dict:
    """채택 규칙(ADR 0021 4항): 검증 적중이 가장 많은 것, 같으면 aucpr이 높은 것.

    '지금' 설정보다 적중이 많지 않으면 '지금'을 돌려준다(바꿀 이유가 없다).
    """
    base = next(t for t in trials if t["name"] == BASELINE)
    top = max(trials, key=lambda t: (t["hit"], t["aucpr"]))
    return top if top["hit"] > base["hit"] else base


def load_trials(path: Path = TRIALS) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def save_trial(trial: dict, path: Path = TRIALS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(trial, ensure_ascii=False) + "\n")


def save_params(trial: dict, path: Path = PARAMS_PATH) -> None:
    """고른 설정을 전체 학습 기간 재학습용으로 적는다. 나무 수는 검증에서 멈춘 값."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**trial["params"], "n_estimators": trial["trees"]}))


def load_params(path: Path = PARAMS_PATH) -> dict:
    if not path.exists():
        raise SystemExit(f"{path}가 없다. `make detect-tune`을 먼저")
    return json.loads(path.read_text())
