"""GNN을 seed만 바꿔 다시 학습하고 계좌 임베딩을 /tmp/gnn_seeds/ 에 저장한다(1단계, torch만 쓴다).
Neo4j·경보 표·data/는 읽기만 한다. 이미 끝난 seed는 건너뛴다(끊겨도 다시 돌리면 이어 간다).
인자: check = 입력만 확인, sample = seed 1개·5에폭(저장 안 함)."""

import json
import sys
import time
from pathlib import Path

import numpy as np
import torch

from aml_kg.detect import garg, gnn, labels
from aml_kg.graph import store

OUT = Path("/tmp/gnn_seeds")
SEEDS = range(15)
mode = sys.argv[1] if len(sys.argv) > 1 else "run"

t0 = time.time()
driver = store.connect()
g = gnn.build(garg.pairs(), gnn.node_features(driver), labels.laundering_keys())
driver.close()
done = [s for s in SEEDS if (OUT / f"seed{s}.npy").exists()]
print(f"계좌 {len(g.ids):,} · 간선 {g.edge_index.shape[1] // 2:,} · 라벨 1 계좌 {int(g.y.sum()):,}"
      f" · 에폭 {gnn.EPOCHS} · 끝난 seed {done} · 읽기 {time.time() - t0:.0f}s")
if mode == "check":
    sys.exit(print("OK"))


def embed(seed: int, epochs: int) -> np.ndarray:
    torch.manual_seed(seed)  # gnn.fit과 같은 순서: seed → 모델 생성 → 학습
    model, _ = gnn.train(g, epochs)
    return gnn.embed(model, g)


if mode == "sample":
    t = time.time()
    out = embed(0, 5)
    secs = (time.time() - t) / 5
    est = secs * gnn.EPOCHS * len(SEEDS) / 60
    print(f"표본: 모양 {out.shape} · 1에폭 {secs:.2f}s · 전체 예상 약 {est:.0f}분(seed {len(SEEDS)}개)")
    sys.exit(print("통과" if out.shape == (len(g.ids), len(gnn.COLUMNS)) else "미달"))

OUT.mkdir(exist_ok=True)
(OUT / "ids.json").write_text(json.dumps(g.ids))
for seed in SEEDS:
    if seed in done:
        continue
    t = time.time()
    out = embed(seed, gnn.EPOCHS)
    np.save(OUT / f"seed{seed}.tmp.npy", out.astype(np.float32))
    (OUT / f"seed{seed}.tmp.npy").rename(OUT / f"seed{seed}.npy")
    y = g.y.numpy()
    print(f"seed {seed:2d} · {time.time() - t:.0f}s · 평균 점수(라벨 1 / 0) "
          f"{out[y == 1, -1].mean():.3f} / {out[y == 0, -1].mean():.3f}", flush=True)
n = len([s for s in SEEDS if (OUT / f"seed{s}.npy").exists()])
print(f"저장된 seed {n}/{len(SEEDS)} → {'통과' if n == len(SEEDS) else '미달'}")
