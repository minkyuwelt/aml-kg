"""seed를 K개 평균하면 흔들림이 얼마나 줄어드는지 센다. 읽기 전용(아무것도 쓰지 않는다). torch는 부르지 않는다.
seed 30개로 xgb_graph·xgb_gnn을 학습해 점수를 모으고, 겹치지 않게 K개씩 묶어 평균 점수로 다시 채점한다.
인자 sample을 주면 seed 2개·학습 행 1/20로 빨리 돈다."""

import sys
import time

import numpy as np
import pyarrow as pa

from aml_kg.detect import data, labels, tiers, xgb
from aml_kg.eval import hit_rate
from aml_kg.eval.split import CHECK_START, EVAL_START

EVENT = 335
sample = "sample" in sys.argv
n_seeds, step, sizes = (2, 20, (1, 2)) if sample else (30, 1, (1, 3, 5, 10))

t0 = time.time()
m = data.load(True, with_gnn=True)
days = labels.laundering_keys()
y = labels.attach(m.keys, days)
budget = labels.count_between(days, EVAL_START.date(), CHECK_START.date())
split = labels.eval_split()
train, ev = ~m.is_eval, m.is_eval
keys = m.keys.filter(pa.array(ev))
n_graph = len(data.TABLE_COLUMNS) + len(data.GRAPH_COLUMNS)
print(f"행(학습 / 평가) {train.sum():,} / {ev.sum():,} · 열 {n_graph} / {len(m.columns)} · 읽기 {time.time() - t0:.0f}s")


def scores(n_cols: int, params: dict) -> np.ndarray:
    model = xgb.fit(m.x[train][::step, :n_cols], y[train][::step], params)
    return model.predict_proba(m.x[ev][:, :n_cols])[:, 1].astype(np.float64)


def table(name: str, score: np.ndarray) -> pa.Table:
    n = keys.num_rows
    return pa.table({
        "model": pa.array([name] * n, pa.string()), "account": keys["account"],
        "alert_date": keys["day"], "score": pa.array(score),
        "tier": pa.array([None] * n, pa.string()),
    })  # fmt: skip


def grade(graph_score: np.ndarray, gnn_score: np.ndarray) -> tuple:
    """(적중, GREEN, 🟢 비율, 놓친 확인 사건 수, 335 판단 점수). make tiers-fit과 같은 계산."""
    graph, gnn = table("xgb_graph", graph_score), table("xgb_gnn", gnn_score)
    judge = tiers.judged(gnn, graph)
    bounds = tiers.fit(gnn, days, budget, judge)
    tier = tiers.assign(gnn["score"].to_numpy(), bounds, judge["score"].to_numpy())
    tiered = gnn.set_column(gnn.schema.get_field_index("tier"), "tier", tier)
    hit = hit_rate.report(split, gnn, days)["main"][-1]["hit"]
    share = tiers.summary(tiered)["green"] / tiered.num_rows
    return hit, bounds[0], share, len(tiers.missed_events(tiered, days)), tiers.event_best(judge, days).get(EVENT, 0.0)


def line(label: str, g: tuple) -> str:
    return f"{label} | 적중 {g[0]:3d} | GREEN {g[1]:.4f} | 🟢 {g[2]:.1%} | 놓침 {g[3]}개 | 335 {g[4]:.3f}"


graph_s, gnn_s = [], []
for seed in range(n_seeds):
    t = time.time()
    graph_s.append(scores(n_graph, {"random_state": seed}))
    gnn_s.append(scores(len(m.columns), {"random_state": seed}))
    print(f"학습 seed {seed:2d} · {time.time() - t:.0f}s", flush=True)
if sample:
    print(f"전체 학습 예상 약 {(time.time() - t) * 30 * 20 / 60:.0f}분 이하(학습 행 20배, seed 30개)")

print("\nK(평균하는 seed 수) | 묶음 수 | 적중 범위 | GREEN 범위 | 🟢 범위(폭) | 🟢 표준편차 | 놓침 있는 묶음 | 335 범위")
for k in sizes:
    t = time.time()
    g = np.array([
        grade(np.mean(graph_s[i : i + k], axis=0), np.mean(gnn_s[i : i + k], axis=0))
        for i in range(0, n_seeds - k + 1, k)
    ])  # fmt: skip
    print(f"{k:2d} | {len(g):2d} | {g[:, 0].min():.0f}~{g[:, 0].max():.0f} | {g[:, 1].min():.3f}~{g[:, 1].max():.3f}"
          f" | {g[:, 2].min():.1%}~{g[:, 2].max():.1%} ({(g[:, 2].max() - g[:, 2].min()) * 100:.1f}%p)"
          f" | {g[:, 2].std() * 100:.1f}%p | {int((g[:, 3] > 0).sum())}/{len(g)}"
          f" | {g[:, 4].min():.3f}~{g[:, 4].max():.3f} | {time.time() - t:.0f}s", flush=True)

print("\n참고")
print(line(f"seed {n_seeds}개 전부 평균", grade(np.mean(graph_s, axis=0), np.mean(gnn_s, axis=0))))
whole = {"subsample": 1.0, "colsample_bytree": 1.0}
print(line("뽑기 없이 한 번(subsample 1, colsample 1)", grade(scores(n_graph, whole), scores(len(m.columns), whole))))
