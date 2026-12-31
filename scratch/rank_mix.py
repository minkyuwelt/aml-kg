"""경보 순위를 xgb_gnn 하나로 매길 때와 xgb_gnn·xgb_graph 등수를 함께 쓸 때의 사건 적중을 센다.
읽기 전용(창고에 아무것도 쓰지 않는다). 학습하지 않는다. 적중 계산은 make eval-hit과 같은 함수.

결과를 보기 전에 적은 기준(둘 다 만족해야 다음 단계로):
1. 주 표 적중이 106/113보다 많다. 2. 평가 사건 전부(걸침 포함)의 놓침이 10개 이하."""

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.eval import hit_rate
from aml_kg.eval.cli import TX_COLUMNS
from aml_kg.eval.split import MAIN_BUDGET, split

labels = lake.read("eval", "tx_labels")
tx = lake.read("aml", "transactions", TX_COLUMNS)
s = split(labels, lake.read("eval", "patterns"), tx.select(["tx_id", "ts"]))
days = hit_rate.laundering_days(labels, tx)
n = s.budgets[MAIN_BUDGET]

a = lake.read("aml", "alerts")
by = {}
for m in ("xgb_gnn", "xgb_graph"):
    one = a.filter(pc.equal(a["model"], m)).select(["account", "alert_date", "score"])
    r = hit_rate.ranked(one)
    by[m] = r.rename_columns(["account", "alert_date", m, f"rank_{m}"])
both = by["xgb_gnn"].join(by["xgb_graph"], ["account", "alert_date"], join_type="inner")
print(f"평가 경보: xgb_gnn {by['xgb_gnn'].num_rows:,} · xgb_graph {by['xgb_graph'].num_rows:,}"
      f" · 둘 다 있는 줄 {both.num_rows:,} (세 숫자가 같아야 함) · 예산 {n:,}")
g, h = (both[f"rank_{m}"].to_numpy().astype(float) for m in ("xgb_gnn", "xgb_graph"))
# 점수 = -등수(클수록 앞). 동점은 xgb_gnn 등수가 앞선 쪽이 먼저
ways = {
    "xgb_gnn만 (지금)": -g,
    "xgb_graph만": -h,
    "좋은 쪽 등수": -(np.minimum(g, h) + g / 1e7),
    "평균 등수": -((g + h) / 2 + g / 1e7),
}
p = s.patterns.filter(s.patterns["in_eval"])
main = set(p.filter(pc.invert(p["straddles"]))["pattern_id"].to_pylist())
every = set(p["pattern_id"].to_pylist())

print(f"\n{'방식':18s} {'주 표 적중':>10s} {'전체 놓침':>8s}   기준 1(>106) · 기준 2(<=10)")
missed = {}
for name, score in ways.items():
    alerts = both.select(["account", "alert_date"]).append_column("score", pa.array(score))
    hit = hit_rate.hit_patterns(hit_rate.select(alerts, n), days)
    missed[name] = every - hit
    k, miss = len(main & hit), len(every - hit)
    print(f"{name:18s} {k:>6d}/{len(main)} {miss:>10d}   {'통과' if k > 106 else '미달'} · "
          f"{'통과' if miss <= 10 else '미달'}")

now = missed["xgb_gnn만 (지금)"]
print("\n== 놓친 사건 (* = 걸친 사건). '새로 잡음'·'새로 놓침'은 지금(xgb_gnn만)과 비교")
for name, ids in missed.items():
    show = " ".join(f"{i}{'' if i in main else '*'}" for i in sorted(ids))
    print(f"-- {name}: {show}")
    if ids != now:
        print(f"   새로 잡음 {sorted(now - ids)} · 새로 놓침 {sorted(ids - now)}")
