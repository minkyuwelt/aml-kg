"""GraphSAGE 계좌 임베딩(ADR 0013). 도전 모델, 비교군 3.

계좌 그래프(무방향 거래 쌍)에 계좌 특징을 얹고 GraphSAGE 2층으로 "2단계 이웃까지의 모양"을 HIDDEN개
숫자로 압축한다(귀납형: 학습 때 없던 계좌도 같은 식으로 임베딩). 라벨은 XGBoost와 같은 학습 기간
(EVAL_START 이전) 세탁 계좌만 쓰고 평가 기간 세탁 계좌는 손실에서 뺀다(평가 정보 누출 방지).
결과 임베딩 + 계좌 점수는 Neo4j Account.gnn_* 에 저장해 XGBoost 열로 붙인다(xgb_gnn).
seed만 다른 GNN을 GNN_SEEDS개 학습한다(ADR 0031). 하나면 seed에 따라 🟢가 10%p 움직인다.
그래프가 메모리에 다 들어가므로(계좌 42만·간선 52만) 이웃 표본 추출 없이 전체 배치로 학습한다.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import torch
from torch import Tensor
from torch_geometric.nn import SAGEConv

from aml_kg import lake
from aml_kg.detect.data import DAY_COLUMNS, GNN_COLUMNS, GNN_HIDDEN, TABLE, graph_features
from aml_kg.eval.split import EVAL_START

HIDDEN = GNN_HIDDEN
# 학습 기간 안의 검증 계좌로 센 값(ADR 0023, docs/runs/2026-12-29-gnn-stop-mac.md). 조기 종료 없음
EPOCHS = 382
LR = 0.01
COLUMNS = GNN_COLUMNS
CHECKPOINT_DIR = Path("data/gnn")
MEAN_COLUMNS = ("rapid_out_ratio_2h",)  # 비율은 평균, 나머지는 합
WRITE = "UNWIND $rows AS r MATCH (a:Account {id: r.id}) SET a += r.props"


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
    return torch.from_numpy(((x - x.mean(axis=0)) / std).astype(np.float32))


def make_graph(
    ids: list[str],
    pairs: list[tuple[str, str]],
    x: np.ndarray,
    positives: set[str],
    trainable: set[str] | None = None,
) -> Graph:
    """계좌 id·거래 쌍·특징 → Graph. positives = 라벨 1 계좌, trainable = 손실에 넣을 계좌."""
    index = {a: i for i, a in enumerate(ids)}
    a = np.fromiter((index[p] for p, _ in pairs), dtype=np.int64, count=len(pairs))
    b = np.fromiter((index[q] for _, q in pairs), dtype=np.int64, count=len(pairs))
    edges = np.stack([np.concatenate([a, b]), np.concatenate([b, a])])
    y = np.fromiter((v in positives for v in ids), dtype=np.float32, count=len(ids))
    train = set(ids) if trainable is None else trainable
    keep = np.fromiter((v in train for v in ids), dtype=bool, count=len(ids))
    return Graph(ids, standardize(x), *map(torch.from_numpy, (edges, y, keep)))


def loss_for(g: Graph) -> torch.nn.Module:
    """양성이 드물어 pos_weight = 음성/양성(손실에 넣는 노드 기준)."""
    pos = g.y[g.train_mask].sum().clamp(min=1)
    return torch.nn.BCEWithLogitsLoss(pos_weight=(g.train_mask.sum() - pos) / pos)


def train(g: Graph, epochs: int = EPOCHS, on_epoch=None) -> tuple[Sage, list[float]]:
    """체크포인트 없는 전체 배치 학습(테스트·표본용)."""
    model = Sage(g.x.shape[1])
    opt = torch.optim.Adam(model.parameters(), lr=LR)
    loss_fn = loss_for(g)
    losses = []
    for epoch in range(epochs):
        losses.append(_step(model, opt, loss_fn, g))
        if on_epoch:
            on_epoch(epoch, losses[-1])
    return model, losses


@torch.no_grad()
def embed(model: Sage, g: Graph) -> np.ndarray:
    """[N, HIDDEN + 1]: 임베딩 HIDDEN열 + 세탁 확률 1열(COLUMNS 순서)."""
    model.eval()
    h, logit = model(g.x, g.edge_index)
    return torch.cat([h, torch.sigmoid(logit).unsqueeze(-1)], dim=1).numpy()


def node_features(driver) -> pa.Table:
    """계좌마다 특징 표 10열의 기간 합(비율은 평균) + 활동 일수 + GDS 2열. account 열이 첫 열."""
    feats = lake.read("aml", TABLE, ("account", "day", *DAY_COLUMNS))
    aggs = [(c, "mean" if c in MEAN_COLUMNS else "sum") for c in DAY_COLUMNS] + [("day", "count")]
    t = feats.group_by("account").aggregate(aggs)
    t = t.rename_columns(["account", *DAY_COLUMNS, "n_days"])
    g = graph_features(driver)
    if g.num_rows == 0:
        raise SystemExit("Neo4j에 pagerank가 없다. `make gds`를 먼저")
    return t.join(g, "account", join_type="left outer")


def positives(laundering: pa.Table) -> tuple[set[str], set[str]]:
    """(학습 기간 세탁 계좌, 평가 기간 세탁 계좌). 앞은 라벨 1, 뒤는 손실에서 뺀다."""
    before = pc.less(laundering["day"], pa.scalar(EVAL_START.date(), pa.date32()))
    train = set(laundering.filter(before)["account"].to_pylist())
    later = set(laundering.filter(pc.invert(before))["account"].to_pylist())
    return train, later - train


def build(pairs: pa.Table, feats: pa.Table, laundering: pa.Table) -> Graph:
    """거래 쌍 + 계좌 특징 + 라벨 → Graph. 특징 표에 없는 계좌는 특징 0."""
    ids = sorted(set(pairs["a"].to_pylist()) | set(pairs["b"].to_pylist()))
    table = pa.table({"account": ids}).join(feats, "account", join_type="left outer")
    table = table.sort_by("account")
    cols = [c for c in table.column_names if c != "account"]
    x = np.column_stack([table[c].to_numpy(zero_copy_only=False).astype("float64") for c in cols])
    train, later = positives(laundering)
    return make_graph(
        ids, list(zip(pairs["a"].to_pylist(), pairs["b"].to_pylist(), strict=True)), x, train,
        trainable=set(ids) - later,
    )  # fmt: skip


def subgraph(g: Graph, n: int) -> Graph:
    """앞 n개 노드와 그 사이 간선만(표본 실행용)."""
    keep = g.edge_index.lt(n).all(dim=0)
    return Graph(g.ids[:n], g.x[:n], g.edge_index[:, keep], g.y[:n], g.train_mask[:n])


def device() -> torch.device:
    return torch.device("mps" if torch.backends.mps.is_available() else "cpu")


def saved_path(kind: str, seed: int) -> Path:
    """last(체크포인트)·best(끝 가중치) 파일. seed 0은 last.pt·best.pt, 나머지는 _s<seed>."""
    return CHECKPOINT_DIR / (f"{kind}.pt" if seed == 0 else f"{kind}_s{seed}.pt")


def checkpoint(seed: int = 0) -> dict | None:
    """이어 달릴 체크포인트 {epoch, model, opt}. 없거나 옛 형식(가중치만)이면 None."""
    path = saved_path("last", seed)
    saved = torch.load(path) if path.exists() else {}
    return saved if "opt" in saved else None


def fit(g: Graph, resume: bool, on_epoch=None, seed: int = 0) -> tuple[Sage, int]:
    """seed 하나로 EPOCHS만큼 고정 학습(ADR 0023). 에폭마다 체크포인트, 끝 상태는 best 파일.

    옵티마이저 상태까지 저장하므로 --resume으로 이어도 한 번에 돌린 것과 같은 가중치가 나온다.
    """
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(seed)
    model = Sage(g.x.shape[1])
    opt = torch.optim.Adam(model.parameters(), lr=LR)
    saved = checkpoint(seed) if resume else None
    if saved:
        model.load_state_dict(saved["model"])
        opt.load_state_dict(saved["opt"])
    start = saved["epoch"] if saved else 0
    loss_fn = loss_for(g)
    for epoch in range(start, EPOCHS):
        loss = _step(model, opt, loss_fn, g)
        state = {"epoch": epoch + 1, "model": model.state_dict(), "opt": opt.state_dict()}
        torch.save(state, saved_path("last", seed))
        if on_epoch:
            on_epoch(epoch, loss)
    torch.save(model.state_dict(), saved_path("best", seed))
    return model, max(start, EPOCHS)


def _step(model: Sage, opt, loss_fn, g: Graph) -> float:
    model.train()
    opt.zero_grad()
    _, logit = model(g.x, g.edge_index)
    loss = loss_fn(logit[g.train_mask], g.y[g.train_mask])
    loss.backward()
    opt.step()
    return float(loss.detach())


def write(driver, g: Graph, out: np.ndarray, columns=COLUMNS, chunk: int = 1_000) -> int:
    """Neo4j Account에 gnn_* 속성(columns)으로. 계좌 수를 돌려준다.

    한 번에 chunk 계좌씩. 1만이면 새 속성 33개를 붙이는 쓰기(seed 1·2)가 트랜잭션 메모리 한도
    1.4GiB를 넘었다(값만 바꾸는 seed 0은 됐다). 1,000은 센 값이 아니라 10분의 1로 잡은 여유다.
    """
    rows = [{"id": a, "props": dict(zip(columns, map(float, r), strict=True))}
            for a, r in zip(g.ids, out, strict=True)]  # fmt: skip
    for start in range(0, len(rows), chunk):
        driver.execute_query(WRITE, rows=rows[start : start + chunk])
    return len(rows)
