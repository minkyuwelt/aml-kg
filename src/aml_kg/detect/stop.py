"""GNN을 몇 에폭에서 멈출지 학습 기간 안의 검증 계좌로 센다(ADR 0023).

옛 `gnn.fit`은 학습 손실이 OLD_PATIENCE번 안 줄면 멈췄다. 학습 손실은 이미 본 계좌의 점수라 외우기
시작한 시점을 알려 주지 못한다. 여기서는 학습 기간 세탁 계좌를 날짜로 나눠 뒤쪽(검증)을 손실에서
빼고, 에폭마다 검증 계좌를 얼마나 앞에 세우는지(평균 정밀도, AP)를 seed 여러 개로 잰다.
평가 기간(EVAL_START~) 라벨은 읽지 않는다. 쓰는 것은 data/gnn/stop*.json뿐(Neo4j·경보 표는 그대로).
"""

import json
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import torch
from sklearn.metrics import average_precision_score

from aml_kg.detect import gnn
from aml_kg.eval.split import EVAL_START

MAX_EPOCHS = 1000  # 200에서는 검증 AP가 아직 오르고 있었다(ADR 0023 덧붙임, 12-29 실측)
OLD_PATIENCE = 5  # 옛 규칙(ADR 0013): 학습 손실이 이만큼 연속으로 안 줄면 멈췄다. 비교용
SEEDS = (0, 1, 2, 3, 4)  # 출발점(가중치 초기값). 흔들림 범위를 보는 최소한
CURVES = Path("data/gnn/stop.jsonl")  # seed마다 한 줄(체크포인트)
CHOSEN = Path("data/gnn/stop.json")


def valid_positives(laundering: pa.Table, boundary: date) -> set[str]:
    """학습 기간 세탁 계좌 중 첫 세탁 날이 경계 이후인 계좌. 경계 앞에도 있으면 학습 쪽."""
    before = pc.less(laundering["day"], pa.scalar(EVAL_START.date(), pa.date32()))
    first = laundering.filter(before).group_by("account").aggregate([("day", "min")])
    late = pc.greater_equal(first["day_min"], pa.scalar(boundary, pa.date32()))
    return set(first.filter(late)["account"].to_pylist())


def holdout(g: gnn.Graph, positives: set[str]) -> torch.Tensor:
    """검증 노드 마스크: 검증 세탁 계좌 + 라벨 0 계좌를 같은 비율로(고정 난수). 손실에서 뺀다.

    비율을 맞추는 이유: 학습 쪽 양성·음성 비가 전체와 같아야 pos_weight가 본 학습과 같다.
    """
    ids = np.array(g.ids)
    y, trainable = g.y.numpy() == 1, g.train_mask.numpy()
    pos = np.isin(ids, list(positives)) & y & trainable
    if not pos.any() or pos.sum() == (y & trainable).sum():
        raise SystemExit("검증 또는 학습 쪽에 세탁 계좌가 없다. 경계 날짜를 확인")
    share = pos.sum() / (y & trainable).sum()
    neg = np.flatnonzero(~y & trainable)
    picked = np.random.default_rng(0).choice(neg, round(len(neg) * share), replace=False)
    pos[picked] = True
    return torch.from_numpy(pos)


def curve(g: gnn.Graph, valid: torch.Tensor, seed: int, epochs: int, on_epoch=None) -> dict:
    """seed 하나로 epochs까지 학습하며 에폭마다 (학습 손실, 검증 AP). 조기 종료 없이 끝까지."""
    torch.manual_seed(seed)
    fit = gnn.Graph(g.ids, g.x, g.edge_index, g.y, g.train_mask & ~valid)
    model = gnn.Sage(g.x.shape[1])
    opt = torch.optim.Adam(model.parameters(), lr=gnn.LR)
    loss_fn = gnn.loss_for(fit)
    y, losses, aps = g.y[valid].numpy(), [], []
    for epoch in range(epochs):
        losses.append(gnn._step(model, opt, loss_fn, fit))
        aps.append(float(average_precision_score(y, gnn.embed(model, g)[valid.numpy(), -1])))
        if on_epoch:
            on_epoch(epoch, aps[-1])
    return {"seed": seed, "loss": losses, "ap": aps}


def loss_epoch(losses: list[float], patience: int = OLD_PATIENCE) -> int:
    """옛 규칙(학습 손실·OLD_PATIENCE)이 고르는 에폭(1부터): 멈출 때까지의 최저 손실."""
    best, at, bad = float("inf"), 0, 0
    for i, loss in enumerate(losses):
        if loss < best:
            best, at, bad = loss, i + 1, 0
        else:
            bad += 1
            if bad >= patience:
                break
    return at


def pick(curves: list[dict]) -> int:
    """seed 평균 검증 AP가 가장 높은 에폭(1부터). 같으면 앞쪽."""
    return int(np.argmax(np.mean([c["ap"] for c in curves], axis=0))) + 1


def summary(curves: list[dict]) -> dict:
    """고른 에폭과 지금 규칙의 비교. keep = 지금 규칙의 평균 AP가 고른 에폭의 평균 AP 이상."""
    chosen = pick(curves)
    now = [loss_epoch(c["loss"]) for c in curves]
    ap_chosen = [c["ap"][chosen - 1] for c in curves]
    ap_now = [c["ap"][e - 1] for c, e in zip(curves, now, strict=True)]
    return {
        "epochs": chosen,
        "ap": float(np.mean(ap_chosen)),
        "ap_range": [min(ap_chosen), max(ap_chosen)],
        "now_epochs": now,
        "now_ap": float(np.mean(ap_now)),
        "now_ap_range": [min(ap_now), max(ap_now)],
        "best_epochs": [int(np.argmax(c["ap"])) + 1 for c in curves],
        "keep": bool(np.mean(ap_now) >= np.mean(ap_chosen)),
        "at_cap": chosen == len(curves[0]["ap"]),
    }


def load(path: Path = CURVES) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def save(row: dict, path: Path = CURVES) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")
