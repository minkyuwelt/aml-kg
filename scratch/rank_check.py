"""두 모델 등수를 함께 쓰는 순위가 다른 곳에서 나빠지지 않는지 센다(예산별·기간별·구간과의 어긋남).
읽기 전용(창고에 아무것도 쓰지 않는다). 학습하지 않는다. 적중 계산은 make eval-hit과 같은 함수.

결과를 보기 전에 적은 기준: 어느 예산·어느 기간에서도 지금(xgb_gnn만)보다
주 표 적중이 줄지 않고 전체 놓침이 늘지 않는다. 하나라도 어기면 채택하지 않는다."""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.eval import hit_rate
from aml_kg.eval.cli import TX_COLUMNS
from aml_kg.eval.split import CHECK_START, MAIN_BUDGET, split

NOW = "xgb_gnn만 (지금)"
labels = lake.read("eval", "tx_labels")
tx = lake.read("aml", "transactions", TX_COLUMNS)
s = split(labels, lake.read("eval", "patterns"), tx.select(["tx_id", "ts"]))
days = hit_rate.laundering_days(labels, tx)
days = days.filter(pc.is_valid(days["pattern_id"]))

a = lake.read("aml", "alerts")
by = {}
for m in ("xgb_gnn", "xgb_graph"):
    one = a.filter(pc.equal(a["model"], m)).select(["account", "alert_date", "score", "tier"])
    r = hit_rate.ranked(one)
    by[m] = r.rename_columns(["account", "alert_date", m, f"tier_{m}", f"rank_{m}"])
both = by["xgb_gnn"].join(by["xgb_graph"], ["account", "alert_date"], join_type="inner")
g, h = (both[f"rank_{m}"].to_numpy().astype(float) for m in ("xgb_gnn", "xgb_graph"))
ways = {  # 점수 = -등수(클수록 앞). 동점은 xgb_gnn 등수가 앞선 쪽이 먼저
    NOW: -g,
    "좋은 쪽 등수": -(np.minimum(g, h) + g / 1e7),
    "평균 등수": -((g + h) / 2 + g / 1e7),
}
p = s.patterns.filter(s.patterns["in_eval"])
main = set(p.filter(pc.invert(p["straddles"]))["pattern_id"].to_pylist())
every = set(p["pattern_id"].to_pylist())
first = {r["pattern_id"]: r["day_min"]
         for r in days.group_by("pattern_id").aggregate([("day", "min")]).to_pylist()}  # fmt: skip
check = {i for i in main if first[i] >= CHECK_START.date()}
groups = {"보정 기간에 시작": main - check, "확인 기간에 시작": check, "걸친 사건": every - main}
print(f"경보 {both.num_rows:,} · 주 표 {len(main)} = 보정 {len(main - check)} + 확인 {len(check)}"
      f" (69 + 44여야 함) · 걸친 사건 {len(every - main)}")


def top(score: np.ndarray, n: int) -> pa.Table:
    alerts = both.select(["account", "alert_date", "tier_xgb_gnn"])
    return hit_rate.select(alerts.append_column("score", pa.array(score)), n)


bad = []
print("\n== 1. 예산별: 주 표 적중 / 전체 놓침")
print(f"{'예산':>14s} | " + " | ".join(f"{w:>14s}" for w in ways))
hits = {}
for mult, n in s.budgets.items():
    hits[mult] = {w: hit_rate.hit_patterns(top(sc, n), days) for w, sc in ways.items()}
    cells = {w: (len(main & x), len(every - x)) for w, x in hits[mult].items()}
    print(f"{mult}배 ({n:,})".rjust(14) + " | "
          + " | ".join(f"{k:>5d} / {m:<6d}" for k, m in cells.values()))
    bad += [f"예산 {mult}배 {w}" for w, (k, m) in cells.items()
            if k < cells[NOW][0] or m > cells[NOW][1]]  # fmt: skip

print(f"\n== 2. 기간별 적중 (예산 {s.budgets[MAIN_BUDGET]:,})")
print(f"{'':>18s} | " + " | ".join(f"{w:>14s}" for w in ways))
for name, ids in groups.items():
    cells = {w: len(ids & x) for w, x in hits[MAIN_BUDGET].items()}
    print(f"{name:>14s} {len(ids):>3d} | " + " | ".join(f"{k:>14d}" for k in cells.values()))
    bad += [f"{name} {w}" for w, k in cells.items() if k < cells[NOW]]

n = s.budgets[MAIN_BUDGET]
tiers = both["tier_xgb_gnn"].to_pylist()
red = sum(t == "red" for t in tiers)
print(f"\n== 3. 순위 상위 {n:,}건의 구간(창고의 xgb_gnn 구간). 전체 🔴 {red:,}건")
for w, sc in ways.items():
    t = top(sc, n)["tier_xgb_gnn"].to_pylist()
    c = {k: sum(x == k for x in t) for k in ("red", "yellow", "green")}
    print(f"{w:16s} 🔴 {c['red']:>5,} · 🟡 {c['yellow']:>5,} · 🟢 {c['green']:>5,}"
          f" · 상위 밖으로 밀린 🔴 {red - c['red']:,}")

print("\n== 판정(미리 적은 기준): " + ("어긴 곳 없음" if not bad else "어긴 곳 " + ", ".join(bad)))
