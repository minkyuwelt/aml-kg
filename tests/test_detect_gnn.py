"""GraphSAGE 임베딩(ADR 0013): 장난감 그래프에서 스머핑 중심 계좌의 점수가 정상보다 높아지는지."""

import numpy as np
import pytest

torch = pytest.importorskip("torch")
from aml_kg.detect import gnn  # noqa: E402


def toy():
    # 스머핑 별 3개(중심 s*, 가지 4개) + 정상 사슬 12개. 특징 2열: 차수, 잡음.
    pairs, ids, positives = [], [], set()
    for k in range(3):
        c = f"s{k}"
        positives.add(c)
        ids.append(c)
        for j in range(4):
            leaf = f"s{k}_{j}"
            ids.append(leaf)
            pairs += [(c, leaf), (leaf, f"sink{k}")]
        ids.append(f"sink{k}")
    chain = [f"n{i}" for i in range(12)]
    ids += chain
    pairs += list(zip(chain, chain[1:], strict=False))
    deg = {a: 0 for a in ids}
    for a, b in pairs:
        deg[a] += 1
        deg[b] += 1
    rng = np.random.default_rng(0)
    x = np.column_stack([[deg[a] for a in ids], rng.normal(size=len(ids))])
    return ids, pairs, x, positives


def test_make_graph_is_undirected_and_standardized():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    assert g.edge_index.shape == (2, 2 * len(pairs)) and g.x.shape == (len(ids), 2)
    assert abs(float(g.x[:, 0].mean())) < 1e-5 and int(g.y.sum()) == 3
    assert bool(g.train_mask.all())


def test_training_separates_smurfing_centers():
    torch.manual_seed(0)
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    model, losses = gnn.train(g, epochs=150)
    out = gnn.embed(model, g)
    assert out.shape == (len(ids), gnn.HIDDEN + 1) and len(gnn.COLUMNS) == gnn.HIDDEN + 1
    assert losses[-1] < losses[0]
    score = dict(zip(ids, out[:, -1], strict=True))
    assert min(score[c] for c in positives) > max(score[f"n{i}"] for i in range(12))


def test_train_mask_limits_the_loss_to_trainable_nodes():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives, trainable={"s0", "n0", "n1"})
    assert int(g.train_mask.sum()) == 3
