"""세탁 사건의 첫 경보부터 🟢가 아닌 첫 경보(잡히는 경보)까지 며칠 걸리는지 센다.
읽기 전용(창고에 아무것도 쓰지 않는다). 학습하지 않는다. 기본 모델의 판단 점수(xgb_gnn·xgb_graph 중 높은 쪽) 기준."""

from collections import Counter

import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.detect import labels, tiers
from aml_kg.eval.split import CHECK_START, EVAL_START

E, C = EVAL_START.date(), CHECK_START.date()
OLD, NEW = 0.3937, tiers.BOUNDS["xgb_gnn"][0]
days = labels.laundering_keys()
days = days.filter(pc.is_valid(days["pattern_id"]))
a = lake.read("aml", "alerts")
gnn, graph = (a.filter(pc.equal(a["model"], m)) for m in ("xgb_gnn", "xgb_graph"))
judge = tiers.judged(gnn, graph).select(["account", "alert_date", "score"])
rows = days.join(judge.rename_columns(["account", "day", "score"]), ["account", "day"], join_type="inner")

start = {r["pattern_id"]: r["day_min"] for r in days.group_by("pattern_id").aggregate([("day", "min")]).to_pylist()}
events: dict[int, list[tuple]] = {}
for r in rows.to_pylist():
    events.setdefault(r["pattern_id"], []).append((r["day"], r["score"]))


def group(p: int) -> str:
    return "학습 기간에서 넘어옴" if start[p] < E else "보정 기간에 시작" if start[p] < C else "확인 사건"


def delay(p: int, green: float) -> tuple[int | None, int]:
    """(첫 경보일부터 잡히는 날까지 일수 또는 None, 그 전에 🟢로 닫힌 경보 수)."""
    first = min(d for d, _ in events[p])
    hit = [d for d, s in events[p] if s >= green]
    if not hit:
        return None, len(events[p])
    return (min(hit) - first).days, sum(d < min(hit) for d, _ in events[p])


print(f"경보가 있는 세탁 사건 {len(events)}개 · GREEN 전 {OLD} / 지금 {NEW}")
print("\n== 1. 첫 경보부터 잡히는 날까지 (0일 = 첫날 바로 잡힘)")
for g in ("보정 기간에 시작", "확인 사건", "학습 기간에서 넘어옴"):
    ps = [p for p in events if group(p) == g]
    for name, green in (("전", OLD), ("지금", NEW)):
        c = Counter(delay(p, green)[0] for p in ps)
        closed = sum(delay(p, green)[1] for p in ps)
        late = sum(n for k, n in c.items() if k is not None and k >= 3)
        print(f"{g}({len(ps)}개) · {name}: 0일 {c[0]} · 1일 {c[1]} · 2일 {c[2]} · 3일 이상 {late}"
              f" · 끝까지 못 잡음 {c[None]} · 잡히기 전에 닫힌 세탁 경보 {closed}건")
print("학습 기간에서 넘어온 사건은 평가 기간의 첫 경보부터 센 것이라 실제 시작부터의 일수가 아니다")

print("\n== 2. 지금 경계에서 하루 이상 늦게 잡히는 사건 (평가 기간에 시작한 사건만)")
for p in sorted(events):
    d_new, closed = delay(p, NEW)
    if start[p] >= E and d_new != 0:
        d_old = delay(p, OLD)[0]
        ev = " ".join(f"{d:%m-%d}:{s:.2f}" for d, s in sorted(events[p]))
        show = ["못 잡음" if d is None else f"{d}일" for d in (d_new, d_old)]
        print(f"사건 {p}({group(p)}): 지금 {show[0]} · 전 {show[1]} · 먼저 닫힌 경보 {closed}건 | {ev}")
