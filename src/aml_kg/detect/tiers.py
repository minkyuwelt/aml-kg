"""세 구간 경계(8단계, ADR 0011). score < GREEN → green(자동 종결), ≥ RED → red, 사이 → yellow.

경계는 코드 상수 BOUNDS. 값은 보정 기간(EVAL_START ≤ 날짜 < CHECK_START)에서 `tiers --fit`이
계산해 출력하고 사람이 옮겨 적는다. 확인 기간(CHECK_START 이후) 세탁 사건 중 경보가 전부 green인
사건이 하나라도 있으면 통과가 아니다. 데이터나 모델 출력이 BOUNDS를 바꾸는 경로는 없다(safety.md).
green 중 REVIEW_ONE_IN건에 하나는 재검토 표본(계좌:날짜 해시, 재현 가능)으로 조사관 큐에 섞는다.
"""

import hashlib
from datetime import date

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg.eval.split import CHECK_START, EVAL_START

# model → (GREEN, RED). `tiers --fit` 출력을 옮겨 적는다. 실측: docs/runs/2026-12-11-tiers-mac.md
BOUNDS: dict[str, tuple[float, float]] = {
    "xgb_graph": (0.1934, 0.9532),  # 기준선 🟢 57.3%
    "xgb_tabular": (0.0939, 0.9598),  # 확인 기간 놓침 2건 → `tiers`가 green을 yellow로 바꿔 쓴다
    "xgb_garg": (0.1187, 0.9556),  # 🟢 52.9%, 사건 335가 GREEN을 끌어내림(ADR 0012). 기본 모델 아님
    "xgb_gnn": (0.0385, 0.9615),  # 기본 모델. 🟢 58.0%·적중 93, 335가 바닥 0.043(ADR 0013)
}
MARGIN = 0.10  # GREEN = 보정 기간 사건별 최고 점수의 최솟값 × (1 - MARGIN)
REVIEW_ONE_IN = 20  # green 20건에 1건(5%) 재검토
MIN_EVENTS = 10  # 보정·확인 기간 각각 세탁 사건이 이보다 적으면 경계를 믿지 않는다
TIERS = ("green", "yellow", "red")


def between(alerts: pa.Table, start: date, end: date | None = None) -> pa.Table:
    """alert_date가 [start, end) 인 경보."""
    cond = pc.greater_equal(alerts["alert_date"], pa.scalar(start, pa.date32()))
    if end:
        cond = pc.and_(cond, pc.less(alerts["alert_date"], pa.scalar(end, pa.date32())))
    return alerts.filter(cond)


def event_best(alerts: pa.Table, days: pa.Table) -> dict[int, float]:
    """사건마다 그 사건의 (계좌, 날짜) 경보 중 최고 점수. 경보가 없는 사건은 빠진다."""
    a = alerts.select(["account", "alert_date", "score"]).rename_columns(
        ["account", "day", "score"]
    )
    joined = days.filter(pc.is_valid(days["pattern_id"])).join(
        a, ["account", "day"], join_type="inner"
    )
    best = joined.group_by("pattern_id").aggregate([("score", "max")])
    return dict(zip(best["pattern_id"].to_pylist(), best["score_max"].to_pylist(), strict=True))


def fit(alerts: pa.Table, days: pa.Table, budget: int) -> tuple[float, float]:
    """보정 기간의 (GREEN, RED). GREEN = 사건별 최고 점수 최솟값 × (1 - MARGIN), RED = 예산 등수."""
    calib = between(alerts, EVAL_START.date(), CHECK_START.date())
    best = event_best(calib, days)
    if not best:
        raise SystemExit("보정 기간에 경보가 붙은 세탁 사건이 없다")
    green = min(best.values()) * (1 - MARGIN)
    scores = np.sort(calib["score"].to_numpy())[::-1]
    red = float(scores[min(budget, len(scores)) - 1])
    return float(green), max(red, green)


def green_if_missing(alerts: pa.Table, days: pa.Table, allow: int) -> tuple[float, float]:
    """참고용: 놓침 allow건을 허용하면 GREEN이 얼마가 되고 평가 경보의 몇 %가 green인가."""
    calib = between(alerts, EVAL_START.date(), CHECK_START.date())
    best = sorted(event_best(calib, days).values())
    green = best[min(allow, len(best) - 1)] * (1 - MARGIN)
    share = float(pc.mean(pc.less(alerts["score"], green)).as_py() or 0.0)
    return green, share


def assign(scores: np.ndarray, bounds: tuple[float, float]) -> pa.Array:
    """점수 → 'green' / 'yellow' / 'red'."""
    green, red = bounds
    idx = np.where(scores < green, 0, np.where(scores >= red, 2, 1))
    return pa.array(np.array(TIERS)[idx], pa.string())


def missed_events(alerts: pa.Table, days: pa.Table) -> list[int]:
    """확인 기간 세탁 사건 중 경보가 전부 green인(또는 경보가 없는) 사건 번호. 0개여야 통과."""
    check_days = days.filter(
        pc.and_(
            pc.is_valid(days["pattern_id"]),
            pc.greater_equal(days["day"], pa.scalar(CHECK_START.date(), pa.date32())),
        )
    )
    events = set(pc.unique(check_days["pattern_id"]).to_pylist())
    seen = alerts.filter(pc.not_equal(alerts["tier"], "green"))
    return sorted(events - set(event_best(seen, check_days)))


def is_review_sample(account: str, day: date) -> bool:
    """green 중 재검토 표본. 해시라 어디서 돌려도 같은 행이 뽑힌다."""
    h = hashlib.sha1(f"{account}:{day}".encode()).digest()
    return int.from_bytes(h[:4], "big") % REVIEW_ONE_IN == 0


def summary(alerts: pa.Table) -> dict[str, int]:
    """구간별 경보 수와 재검토 표본 수."""
    counts = pc.value_counts(alerts["tier"]).to_pylist()
    out = {t: 0 for t in TIERS}
    out.update({c["values"]: c["counts"] for c in counts})
    green = alerts.filter(pc.equal(alerts["tier"], "green"))
    out["review"] = sum(
        is_review_sample(a, d)
        for a, d in zip(green["account"].to_pylist(), green["alert_date"].to_pylist(), strict=True)
    )
    return out


def events_between(days: pa.Table, start: date, end: date | None = None) -> int:
    """[start, end) 날짜에 세탁 거래가 있는 사건 수."""
    d = days.filter(pc.is_valid(days["pattern_id"]))
    d = between(d.rename_columns([*d.column_names[:-1], "alert_date"]), start, end)
    return pc.count_distinct(d["pattern_id"]).as_py()


def without_green(alerts: pa.Table) -> pa.Table:
    """놓침이 있는 모델: green을 전부 yellow로(🟢 꺼짐). 표는 그대로 두고 tier 열만 바꾼다."""
    tier = pc.if_else(pc.equal(alerts["tier"], "green"), "yellow", alerts["tier"])
    return alerts.set_column(alerts.schema.get_field_index("tier"), "tier", tier)
