"""세 구간 경계(8단계, ADR 0011). score < GREEN → green(자동 종결), ≥ RED → red, 사이 → yellow.

경계는 코드 상수 BOUNDS. 값은 보정 기간(EVAL_START ≤ 날짜 < CHECK_START)에서 `tiers --fit`이
계산해 출력하고 사람이 옮겨 적는다. GREEN은 보정 기간에 경보가 있는 사건(보정 사건)마다 그 사건의
경보 전체에서 최고 점수를 구해 정한다. 날짜로 자른 조각만 보지 않는다(ADR 0032).
CHECK_START부터 새로 시작한 세탁 사건(확인 사건) 중
경보가 전부 green인 사건이 하나라도 있으면 통과가 아니다(ADR 0027).
데이터나 모델 출력이 BOUNDS를 바꾸는 경로는 없다(safety.md).
green 중 REVIEW_ONE_IN건에 하나는 재검토 표본(계좌:날짜 해시, 재현 가능)으로 조사관 큐에 섞는다.
SECOND에 있는 모델은 🟢만 두 모델 점수 중 높은 쪽으로 판단한다(ADR 0022). 🔴·순위는 자기 점수.
"""

import hashlib
from datetime import date

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg.eval.split import CHECK_START, EVAL_START

# model → (GREEN, RED). `tiers --fit` 출력을 옮겨 적는다
BOUNDS: dict[str, tuple[float, float]] = {
    # seed 5개 평균(ADR 0030) 뒤 다시 맞춘 값. 놓침은 넷 다 0.
    # 실측: docs/runs/2026-12-30-seed-average-adopt-mac.md
    "xgb_graph": (0.3937, 0.9578),  # 기준선. 🟢 82.0%
    "xgb_tabular": (0.3259, 0.9597),  # 🟢 71.4%
    "xgb_garg": (0.2256, 0.9538),  # 🟢 73.4%, 사건 331이 GREEN을 끌어내림. 기본 모델 아님
    # 기본 모델(GNN 3개 평균, ADR 0031). GREEN은 xgb_graph와 높은 쪽 점수 기준(ADR 0022)
    # 🟢 80.2%, 적중 104/113, 놓침 0. 실측: docs/runs/2026-12-31-gnn-seed-average-mac.md
    # 그 전 값은 0.5786(89.4%. GNN 하나, seed 0 혼자 높았던 값). GREEN이 xgb_graph와 같은 것은
    # 바닥 사건(291)의 판단 점수를 xgb_graph 쪽이 정하기 때문이다
    "xgb_gnn": (0.3937, 0.9520),
}
# model → 🟢를 함께 판단하는 모델. 둘 다 GREEN 아래여야 green(ADR 0022)
SECOND: dict[str, str] = {"xgb_gnn": "xgb_graph"}
KEY = ["account", "alert_date"]
# GREEN = 보정 사건별 최고 점수(사건 전체 경보, ADR 0032)의 최솟값 × (1 - MARGIN)
# 센 값(ADR 0024): 보정 기간(09-08~09) 최저 사건(291, 0.6294)이 둘째(305, 0.7992)보다 21.2% 낮았다
# → 올림 0.22(docs/runs/2026-12-30-fx-convert-mac.md). 처음 값 0.10, 그다음 0.20(센 값 0.195)
MARGIN = 0.22
REVIEW_ONE_IN = 20  # green 20건에 1건(5%) 재검토
MIN_EVENTS = 10  # 보정 기간 사건·확인 사건 각각 이보다 적으면 경계를 믿지 않는다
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


def calib_best(alerts: pa.Table, days: pa.Table) -> dict[int, float]:
    """보정 사건(보정 기간에 경보가 있는 사건)마다 그 사건의 경보 전체에서 최고 점수(ADR 0032).

    보정 기간 뒤로 이어지는 사건을 날짜로 자르면 뒤에서 잡히는 사건이 낮은 점수로 적힌다.
    """
    seen = event_best(between(alerts, EVAL_START.date(), CHECK_START.date()), days)
    whole = event_best(alerts, days)
    return {p: whole[p] for p in seen}


def judged(alerts: pa.Table, second: pa.Table) -> pa.Table:
    """🟢 판단용 표: score를 두 모델 점수 중 높은 쪽으로 바꾼다. 행 순서는 alerts 그대로."""
    other = second.select([*KEY, "score"]).rename_columns([*KEY, "other"])
    mine = alerts.select([*KEY, "score"]).append_column("i", pa.array(np.arange(alerts.num_rows)))
    both = mine.join(other, KEY).sort_by("i")
    if both.num_rows != alerts.num_rows or both["other"].null_count:
        raise SystemExit("두 모델의 (계좌, 날짜)가 다르다. 둘 다 make detect-xgb로 다시 쓴다")
    top = pc.max_element_wise(both["score"], both["other"])
    return alerts.set_column(alerts.schema.get_field_index("score"), "score", top)


def fit(
    alerts: pa.Table, days: pa.Table, budget: int, judge: pa.Table | None = None
) -> tuple[float, float]:
    """(GREEN, RED). GREEN = 보정 사건별 최고 점수 최솟값 × (1 - MARGIN), RED = 보정 기간 예산 등수.

    judge(🟢 판단용 표)를 주면 GREEN만 그 점수로 정한다.
    """
    calib = between(alerts, EVAL_START.date(), CHECK_START.date())
    best = calib_best(alerts if judge is None else judge, days)
    if not best:
        raise SystemExit("보정 기간에 경보가 붙은 세탁 사건이 없다")
    green = min(best.values()) * (1 - MARGIN)
    scores = np.sort(calib["score"].to_numpy())[::-1]
    red = float(scores[min(budget, len(scores)) - 1])
    return float(green), max(red, green)


def green_if_missing(alerts: pa.Table, days: pa.Table, allow: int) -> tuple[float, float]:
    """참고용: 놓침 allow건을 허용하면 GREEN이 얼마가 되고 평가 경보의 몇 %가 green인가."""
    best = sorted(calib_best(alerts, days).values())
    green = best[min(allow, len(best) - 1)] * (1 - MARGIN)
    share = float(pc.mean(pc.less(alerts["score"], green)).as_py() or 0.0)
    return green, share


def floor(alerts: pa.Table, days: pa.Table, k: int = 3) -> list[tuple[int, float]]:
    """보정 사건 중 최고 점수가 가장 낮은 k개 (사건 번호, 점수), 낮은 순."""
    return sorted(calib_best(alerts, days).items(), key=lambda kv: kv[1])[:k]


def counted_margin(alerts: pa.Table, days: pa.Table) -> float:
    """센 여유(ADR 0024): 가장 낮은 사건이 없었다면 그 사건은 경계(둘째 점수)보다 얼마나 아래였나.

    1 - 최저 / 둘째. 보정 기간에서 실제로 본 "한 사건이 주는 놀람"의 크기다.
    """
    (_, lowest), (_, second) = floor(alerts, days, 2)
    return 1 - lowest / second


def assign(
    scores: np.ndarray, bounds: tuple[float, float], judge: np.ndarray | None = None
) -> pa.Array:
    """점수 → 'green' / 'yellow' / 'red'. judge를 주면 green만 그 점수로 가른다."""
    green, red = bounds
    low = (scores if judge is None else judge) < green
    idx = np.where(low, 0, np.where(scores >= red, 2, 1))
    return pa.array(np.array(TIERS)[idx], pa.string())


def _events(days: pa.Table, cond: pa.Array) -> set[int]:
    return set(pc.unique(days.filter(cond)["pattern_id"]).to_pylist()) - {None}


def check_events(days: pa.Table) -> set[int]:
    """확인 사건: 첫 세탁 거래가 CHECK_START 이후인 사건. 경계를 정할 때 보지 않은 사건이다."""
    check = pa.scalar(CHECK_START.date(), pa.date32())
    return _events(days, pc.greater_equal(days["day"], check)) - _events(
        days, pc.less(days["day"], check)
    )


def _not_green(alerts: pa.Table, days: pa.Table) -> set[int]:
    return set(event_best(alerts.filter(pc.not_equal(alerts["tier"], "green")), days))


def missed_events(alerts: pa.Table, days: pa.Table) -> list[int]:
    """확인 사건 중 경보가 전부 green인(또는 경보가 없는) 사건 번호. 0개여야 통과."""
    return sorted(check_events(days) - _not_green(alerts, days))


def green_tails(alerts: pa.Table, days: pa.Table) -> list[int]:
    """참고용: 보정 기간에 시작해 CHECK_START를 넘긴 사건 중, 넘긴 뒤의 경보가 전부 green인 사건.

    사건 전체로는 보정 기간에 잡힌 것이라 놓침이 아니다(ADR 0027). 꼬리가 조용히 닫히는 수를 본다.
    """
    check = pa.scalar(CHECK_START.date(), pa.date32())
    late = days.filter(pc.greater_equal(days["day"], check))
    tails = _events(late, pc.is_valid(late["pattern_id"])) - check_events(days)
    return sorted(tails - _not_green(alerts, late))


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
