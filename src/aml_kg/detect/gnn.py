"""GraphSAGE 계좌 임베딩(ADR 0013). 도전 모델, 비교군 3.

계좌 그래프(무방향 거래 쌍)에 계좌 특징을 얹고 GraphSAGE 2층으로 "2단계 이웃까지의 모양"을 HIDDEN개
숫자로 압축한다(귀납형: 학습 때 없던 계좌도 같은 식으로 임베딩). 라벨은 보정 기간 세탁 계좌만 쓰고,
결과 임베딩 + 계좌 점수는 Neo4j Account.gnn_* 에 저장해 XGBoost 열로 붙인다(xgb_gnn).
그래프가 메모리에 다 들어가므로(계좌 42만·간선 52만) 이웃 표본 추출 없이 전체 배치로 학습한다.
"""

from dataclasses import dataclass

import numpy as np
import torch
from torch import Tensor
from torch_geometric.nn import SAGEConv

HIDDEN = 32
EPOCHS = 50
LR = 0.01
COLUMNS = (*(f"gnn_{i}" for i in range(HIDDEN)), "gnn_score")


@dataclass(frozen=True)
class Graph:
    ids: list[str]  # 노드 번호 → 계좌 id
    x: Tensor  # [N, F] 표준화된 특징
    edge_index: Tensor  # [2, 2E] 양방향
    y: Tensor  # [N] 0/1 float, 라벨 없는 노드는 0
    train_mask: Tensor  # [N] bool, 손실에 넣는 노드


class Sage(torch.nn.Module):
    """SAGEConv 2층 → 임베딩(HIDDEN) → 선형 1 = 세탁 로짓."""

    def __init__(self, in_dim: int):
        super().__init__()
        self.conv1 = SAGEConv(in_dim, HIDDEN)
        self.conv2 = SAGEConv(HIDDEN, HIDDEN)
        self.out = torch.nn.Linear(HIDDEN, 1)

    def forward(self, x: Tensor, edge_index: Tensor) -> tuple[Tensor, Tensor]:
        h = torch.relu(self.conv1(x, edge_index))
        h = self.conv2(h, edge_index)
        return h, self.out(torch.relu(h)).squeeze(-1)


def standardize(x: np.ndarray) -> Tensor:
    """결측 → 0, log1p(음수 아닌 열), 열마다 평균 0·표준편차 1."""
    x = np.nan_to_num(x.astype("float64"))
    nonneg = (x >= 0).all(axis=0)
    x[:, nonneg] = np.log1p(x[:, nonneg])
    std = x.std(axis=0)
    std[std == 0] = 1
    return torch.tensor((x - x.mean(axis=0)) / std, dtype=torch.float32)


def make_graph(
    ids: list[str],
    pairs: list[tuple[str, str]],
    x: np.ndarray,
    positives: set[str],
    trainable: set[str] | None = None,
) -> Graph:
    """계좌 id·거래 쌍·특징 → Graph. positives = 라벨 1 계좌, trainable = 손실에 넣을 계좌."""
    index = {a: i for i, a in enumerate(ids)}
    src = [index[a] for a, b in pairs] + [index[b] for a, b in pairs]
    dst = [index[b] for a, b in pairs] + [index[a] for a, b in pairs]
    y = torch.tensor([float(a in positives) for a in ids])
    mask = torch.tensor([trainable is None or a in trainable for a in ids])
    return Graph(ids, standardize(x), torch.tensor([src, dst], dtype=torch.long), y, mask)


def train(g: Graph, epochs: int = EPOCHS, on_epoch=None) -> tuple[Sage, list[float]]:
    """전체 배치 학습. 양성이 드물어 pos_weight = 음성/양성. 에폭마다 on_epoch(epoch, loss)."""
    model = Sage(g.x.shape[1])
    opt = torch.optim.Adam(model.parameters(), lr=LR)
    y, m = g.y[g.train_mask], g.train_mask
    pos = y.sum().clamp(min=1)
    loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=(len(y) - pos) / pos)
    losses = []
    for epoch in range(epochs):
        model.train()
        opt.zero_grad()
        _, logit = model(g.x, g.edge_index)
        loss = loss_fn(logit[m], y)
        loss.backward()
        opt.step()
        losses.append(float(loss.detach()))
        if on_epoch:
            on_epoch(epoch, float(loss))
    return model, losses


@torch.no_grad()
def embed(model: Sage, g: Graph) -> np.ndarray:
    """[N, HIDDEN + 1]: 임베딩 HIDDEN열 + 세탁 확률 1열(COLUMNS 순서)."""
    model.eval()
    h, logit = model(g.x, g.edge_index)
    return torch.cat([h, torch.sigmoid(logit).unsqueeze(-1)], dim=1).numpy()
