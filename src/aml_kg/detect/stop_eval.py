"""검증으로 고른 에폭(stop.json)으로 GNN을 다시 학습해 평가 기간에서 채점한다(ADR 0023 6항).

seed마다: 학습 기간 라벨 전부로 E에폭 고정 학습 → 임베딩 33열을 메모리에서 특징 행렬에 붙임
→ XGBoost → 주 표 적중과 🟢 비율(ADR 0022 방식).
Neo4j `gnn_*`·`data/gnn/best.pt`·`xgb_gnn` 경보는 건드리지 않는다.
쓰는 것은 후보(seed 0)의 `xgb_gnn_stop` 경보와 data/gnn/stop/ 아래 파일뿐이다.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pyarrow as pa
import torch

from aml_kg.detect import gnn, stop, tiers, xgb
from aml_kg.detect.data import GNN_COLUMNS, Matrix
from aml_kg.eval import hit_rate
from aml_kg.eval.split import Split

MODEL = "xgb_gnn_stop"
CANDIDATE_SEED = 0  # 후보는 미리 정한 seed 하나. 나머지는 흔들림 범위 기록용(ADR 0023 6항)
NOW = {"hit": 99, "green": 0.727}  # 지금 xgb_gnn. docs/runs/2026-12-29-green-margin-mac.md
SAME_HITS = 3  # 적중 차이가 이 안쪽이면 "올랐다"가 아니라 "재현되는 가중치"(ADR 0021 덧붙임)
ROWS = Path("data/gnn/stop/eval.jsonl")  # seed마다 한 줄(체크포인트)
WEIGHTS = Path("data/gnn/stop/seed0.pt")


@dataclass(frozen=True)
class Exam:
    """채점에 쓰는 것 묶음. 라벨은 여기(평가 코드)까지만 온다."""

    second: pa.Table  # 🟢를 함께 판단하는 모델(xgb_graph)의 경보
    days: pa.Table  # 세탁 거래의 (pattern_id, account, day)
    split: Split
    budget: int  # 보정 기간 예산(RED 경계용)


def chosen() -> int:
    """1단계가 고른 에폭. 없거나 "지금 규칙 유지"였으면 채점할 후보가 없다."""
    if not stop.CHOSEN.exists():
        raise SystemExit(f"{stop.CHOSEN}이 없다. `make gnn-stop`을 먼저")
    s = json.loads(stop.CHOSEN.read_text())
    if s["keep"]:
        raise SystemExit("1단계 결론이 '지금 규칙 유지'다. 채점할 후보가 없다(ADR 0023 5항)")
    return s["epochs"]


def embed_fixed(g: gnn.Graph, seed: int, epochs: int, on_epoch=None) -> tuple[gnn.Sage, np.ndarray]:
    """seed를 고정하고 epochs만큼만 학습(조기 종료 없음) → (모델, 임베딩 + 점수)."""
    torch.manual_seed(seed)
    model, _ = gnn.train(g, epochs, on_epoch)
    return model, gnn.embed(model, g)


def attach(m: Matrix, ids: list[str], out: np.ndarray) -> Matrix:
    """특징 행렬 오른쪽에 GNN 33열을 계좌로 붙인다. 그래프에 없는 계좌는 결측(Neo4j 경로와 같다)."""
    index = {a: i for i, a in enumerate(ids)}
    rows = np.array([index.get(a, -1) for a in m.keys["account"].to_pylist()])
    extra = np.where(rows[:, None] >= 0, out[rows].astype("float64"), np.nan)
    return Matrix(m.keys, np.column_stack([m.x, extra]), m.columns + GNN_COLUMNS)


def alerts_for(m: Matrix, y: np.ndarray, step: int = 1) -> pa.Table:
    """학습 기간 행(step번째마다)으로 XGBoost를 맞춰 평가 기간 경보 표를 만든다. 쓰지 않는다."""
    train = ~m.is_eval
    models = xgb.fit(m.x[train][::step], y[train][::step])
    return xgb.alerts(models, m, MODEL, xgb.tx_snapshot_id())


def score(alerts: pa.Table, exam: Exam) -> dict:
    """주 표 적중(걸침 제외·2배 예산)과 🟢 비율. GREEN은 `tiers --fit`과 같은 계산으로 다시 맞춘다.

    확인 사건(CHECK_START부터 시작) 중 전부 green인 사건이 있으면 🟢를 켤 수 없으므로 비율은 0이다.
    """
    main = hit_rate.report(exam.split, alerts, exam.days)["main"][-1]
    judge = tiers.judged(alerts, exam.second)
    bounds = tiers.fit(alerts, exam.days, exam.budget, judge)
    tier = tiers.assign(alerts["score"].to_numpy(), bounds, judge["score"].to_numpy())
    tiered = alerts.set_column(alerts.schema.get_field_index("tier"), "tier", tier)
    missed = tiers.missed_events(tiered, exam.days)
    green = 0.0 if missed else tiers.summary(tiered)["green"] / tiered.num_rows
    return {"hit": main["hit"], "events": main["eval"], "green": green,
            "green_bound": bounds[0], "missed": len(missed)}  # fmt: skip


def matches_record(now: dict) -> bool:
    """지금 모델을 이 채점기로 다시 채점한 값이 기록(NOW)과 같은가. 다르면 비교가 안 된다."""
    return now["hit"] == NOW["hit"] and abs(now["green"] - NOW["green"]) < 0.001


def adopt(now: dict, candidate: dict) -> bool:
    """적중·🟢 둘 다 지금 이상이고 하나는 더 클 때만(ADR 0023 6항)."""
    hit, green = candidate["hit"] - now["hit"], candidate["green"] - now["green"]
    return hit >= 0 and green >= 0 and (hit > 0 or green > 0)


def keep_candidate(model: gnn.Sage, alerts: pa.Table) -> str:
    """후보 가중치를 따로 저장하고 경보를 xgb_gnn_stop으로 쓴다(xgb_gnn 행은 그대로)."""
    WEIGHTS.parent.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), WEIGHTS)
    return xgb.publish(alerts, MODEL)
