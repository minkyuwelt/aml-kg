"""GraphSAGE 임베딩(ADR 0013): 장난감 그래프에서 스머핑 중심 계좌의 점수가 정상보다 높아지는지."""

from datetime import date

import numpy as np
import pyarrow as pa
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


def test_build_labels_training_period_only_and_masks_eval_launderers():
    pairs = pa.table({"a": ["A", "B", "C"], "b": ["B", "C", "D"]})
    feats = pa.table({"account": ["A", "B"], "f1": [1.0, 2.0], "f2": [0.0, 5.0]})
    laundering = pa.table(
        {"pattern_id": pa.array([1, 2], pa.int32()), "account": ["A", "D"],
         "day": pa.array([date(2022, 9, 1), date(2022, 9, 10)], pa.date32())}
    )  # fmt: skip
    g = gnn.build(pairs, feats, laundering)
    assert g.ids == ["A", "B", "C", "D"] and g.x.shape == (4, 2)
    assert g.y.tolist() == [1.0, 0.0, 0.0, 0.0]  # D는 평가 기간 세탁이라 라벨 0
    assert g.train_mask.tolist() == [True, True, True, False]  # 그리고 손실에서 뺀다


def test_subgraph_keeps_edges_inside_the_first_n_nodes():
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    sub = gnn.subgraph(g, 6)  # s0, s0_0..s0_3, sink0
    assert len(sub.ids) == 6 and sub.x.shape[0] == 6
    assert bool(sub.edge_index.lt(6).all()) and sub.edge_index.shape[1] == 16


def test_fit_resumes_from_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(gnn, "CHECKPOINT_DIR", tmp_path)
    monkeypatch.setattr(gnn, "EPOCHS", 3)
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    _, epochs = gnn.fit(g, resume=False)
    assert epochs == 3 and (tmp_path / "best.pt").exists()
    monkeypatch.setattr(gnn, "EPOCHS", 5)
    resumed, epochs = gnn.fit(g, resume=True)
    assert epochs == 5
    straight, _ = gnn.fit(g, resume=False)  # 이어 달린 것과 한 번에 돌린 것이 같아야 한다
    assert np.array_equal(gnn.embed(resumed, g), gnn.embed(straight, g))


def test_fit_keeps_each_seed_in_its_own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(gnn, "CHECKPOINT_DIR", tmp_path)
    monkeypatch.setattr(gnn, "EPOCHS", 3)
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    zero, _ = gnn.fit(g, resume=False)
    one, _ = gnn.fit(g, resume=False, seed=1)
    assert (tmp_path / "best.pt").exists() and (tmp_path / "best_s1.pt").exists()
    assert not np.array_equal(gnn.embed(zero, g), gnn.embed(one, g))
    again, _ = gnn.fit(g, resume=True)  # seed 1을 돌린 뒤에도 seed 0의 체크포인트가 남아 있다
    assert gnn.checkpoint(1)["epoch"] == 3 and np.array_equal(
        gnn.embed(again, g), gnn.embed(zero, g)
    )


def test_fit_ignores_old_checkpoints_and_matches_the_scored_candidate(tmp_path, monkeypatch):
    from aml_kg.detect import stop_eval

    monkeypatch.setattr(gnn, "CHECKPOINT_DIR", tmp_path)
    monkeypatch.setattr(gnn, "EPOCHS", 4)
    ids, pairs, x, positives = toy()
    g = gnn.make_graph(ids, pairs, x, positives)
    torch.save(gnn.Sage(2).state_dict(), tmp_path / "last.pt")  # 옛 형식: 가중치만
    assert gnn.checkpoint() is None
    model, _ = gnn.fit(g, resume=True)
    _, scored = stop_eval.embed_fixed(g, stop_eval.CANDIDATE_SEED, 4)  # 채점한 후보와 같은 학습
    assert np.array_equal(gnn.embed(model, g), scored)
