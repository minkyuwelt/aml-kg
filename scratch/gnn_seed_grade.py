"""GNN seed마다 xgb_gnn(XGBoost seed 5개 평균, ADR 0030)을 학습해 채점한다(2단계, torch는 부르지 않는다).
읽기 전용. 1단계가 /tmp/gnn_seeds/ 에 저장한 임베딩을 읽는다. 인자 sample = GNN seed 2개·학습 행 1/20."""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pyarrow as pa

from aml_kg.detect import data, labels, tiers, xgb
from aml_kg.eval import hit_rate
from aml_kg.eval.split import CHECK_START, EVAL_START

OUT = Path("/tmp/gnn_seeds")
EVENT = 335
sample = "sample" in sys.argv
seeds = sorted(int(p.stem[4:]) for p in OUT.glob("seed*.npy") if ".tmp" not in p.name)
seeds, step, sizes = (seeds[:2], 20, (1, 2)) if sample else (seeds, 1, (1, 3, 5))
if len(seeds) < 2:
    raise SystemExit(f"{OUT}에 임베딩이 2개 미만이다. 1단계를 먼저")

t0 = time.time()
m = data.load(True, with_gnn=True)  # 끝 33열 = 지금 Neo4j의 GNN 값(make gnn, seed 0)
days = labels.laundering_keys()
y = labels.attach(m.keys, days)
budget = labels.count_between(days, EVAL_START.date(), CHECK_START.date())
split = labels.eval_split()
train, ev = ~m.is_eval, m.is_eval
keys = m.keys.filter(pa.array(ev))
n_graph = len(data.TABLE_COLUMNS) + len(data.GRAPH_COLUMNS)
ids = json.loads((OUT / "ids.json").read_text())
index = {a: i for i, a in enumerate(ids)}
rows = np.array([index.get(a, -1) for a in m.keys["account"].to_pylist()])
print(f"행(학습 / 평가) {train.sum():,} / {ev.sum():,} · GNN seed {len(seeds)}개 · 읽기 {time.time() - t0:.0f}s")


def scores(x: np.ndarray) -> np.ndarray:
    return xgb.score(xgb.fit(x[train][::step], y[train][::step]), x[ev])


def with_seed(seed: int) -> np.ndarray:
    """특징 13열 + 그 seed의 GNN 33열. 그래프에 없는 계좌는 결측(Neo4j 경로와 같다)."""
    out = np.load(OUT / f"seed{seed}.npy").astype("float64")
    return np.column_stack([m.x[:, :n_graph], np.where(rows[:, None] >= 0, out[rows], np.nan)])


def table(name: str, score: np.ndarray) -> pa.Table:
    n = keys.num_rows
    return pa.table({
        "model": pa.array([name] * n, pa.string()), "account": keys["account"],
        "alert_date": keys["day"], "score": pa.array(score),
        "tier": pa.array([None] * n, pa.string()),
    })  # fmt: skip


def grade(gnn_score: np.ndarray) -> tuple:
    """(적중, GREEN, 🟢 비율, 놓친 확인 사건 수, 335 판단 점수). make tiers-fit과 같은 계산."""
    gnn = table("xgb_gnn", gnn_score)
    judge = tiers.judged(gnn, graph)
    bounds = tiers.fit(gnn, days, budget, judge)
    tier = tiers.assign(gnn["score"].to_numpy(), bounds, judge["score"].to_numpy())
    tiered = gnn.set_column(gnn.schema.get_field_index("tier"), "tier", tier)
    hit = hit_rate.report(split, gnn, days)["main"][-1]["hit"]
    share = tiers.summary(tiered)["green"] / tiered.num_rows
    return hit, bounds[0], share, len(tiers.missed_events(tiered, days)), tiers.event_best(judge, days).get(EVENT, 0.0)


def line(label: str, g: tuple) -> str:
    return f"{label} | 적중 {g[0]:3d} | GREEN {g[1]:.4f} | 🟢 {g[2]:.1%} | 놓침 {g[3]}개 | 335 {g[4]:.3f}"


graph = table("xgb_graph", scores(m.x[:, :n_graph]))  # 🟢를 함께 판단하는 모델. GNN과 무관해 한 번만
print(line("지금 Neo4j의 GNN(make 결과와 같아야 함)", grade(scores(m.x))), flush=True)
by_seed = []
for seed in seeds:
    t = time.time()
    by_seed.append(scores(with_seed(seed)))
    print(line(f"GNN seed {seed:2d}", grade(by_seed[-1])) + f" | {time.time() - t:.0f}s", flush=True)

print("\nK(평균하는 GNN seed 수) | 묶음 수 | 적중 범위 | GREEN 범위 | 🟢 범위(폭) | 놓침 있는 묶음 | 335 범위")
for k in sizes:
    g = np.array([grade(np.mean(by_seed[i : i + k], axis=0)) for i in range(0, len(seeds) - k + 1, k)])
    print(f"{k:2d} | {len(g):2d} | {g[:, 0].min():.0f}~{g[:, 0].max():.0f} | {g[:, 1].min():.3f}~{g[:, 1].max():.3f}"
          f" | {g[:, 2].min():.1%}~{g[:, 2].max():.1%} ({(g[:, 2].max() - g[:, 2].min()) * 100:.1f}%p)"
          f" | {int((g[:, 3] > 0).sum())}/{len(g)} | {g[:, 4].min():.3f}~{g[:, 4].max():.3f}", flush=True)
