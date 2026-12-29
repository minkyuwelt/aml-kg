"""두 정답지로 rapidfuzz와 Splink를 같은 표에(ADR 0019). 라벨을 읽는 유일한 매칭 코드.
학습용 쌍(train_pairs, ADR 0020)도 여기서 뽑는다. 평가 표본과 pair_id가 겹치지 않는다.

1차 eval.sanction_pairs 표본: 사람 판정(positive/negative) 쌍 → 정밀도·재현율·F1.
2차 eval.planted_matches: 심은 300명이 제 제재 엔티티와 문턱을 넘는가 → 변형별 재현율.
"""

import random
from dataclasses import dataclass

import pyarrow as pa

from aml_kg.match import fuzzy, prep
from aml_kg.sanctions.schema import SCHEMAS

PAIRS_SAMPLE = 10_000  # 결과를 보기 전에 고정
TRAIN_SAMPLE = 20_000  # m 학습용. 평가 표본을 뺀 나머지에서(ADR 0020)
TRAIN_SEED = 1
OUTSIDE_SAMPLE = (
    500  # rapidfuzz의 정답지 밖 매치율은 고객 500명 표본(전수는 28.8만 이름 × 16.6만 명)
)
NAMES_CAP = 5  # 쌍 한쪽당 이름 수 상한(caption 먼저)
SEED = 0


@dataclass(frozen=True)
class PairRow:
    pair_id: int
    positive: bool
    left: list[str]
    right: list[str]
    left_meta: tuple[str | None, str | None]  # birth, nationality
    right_meta: tuple[str | None, str | None]


def sample_pairs(table: pa.Table, n: int = PAIRS_SAMPLE, seed: int = SEED) -> list[PairRow]:
    """평가 표본: Person·Company·Organization끼리, 라틴 caption인 쌍만 n개 무작위(시드 고정)."""
    rows = _eligible(table)
    return random.Random(seed).sample(rows, min(n, len(rows)))


def train_pairs(
    table: pa.Table, n: int = TRAIN_SAMPLE, seed: int = TRAIN_SEED, eval_n: int = PAIRS_SAMPLE
) -> list[PairRow]:
    """학습 표본: 같은 조건의 쌍에서 평가 표본(eval_n개)을 뺀 나머지 중 n개."""
    held_out = {p.pair_id for p in sample_pairs(table, eval_n)}
    rows = [p for p in _eligible(table) if p.pair_id not in held_out]
    return random.Random(seed).sample(rows, min(n, len(rows)))


def _eligible(table: pa.Table) -> list[PairRow]:
    rows = []
    for r in table.to_pylist():
        if r["left_schema"] not in SCHEMAS or r["right_schema"] not in SCHEMAS:
            continue
        if not (r["left_caption"].isascii() and r["right_caption"].isascii()):
            continue
        rows.append(
            PairRow(
                r["pair_id"],
                r["judgement"] == "positive",
                _names(r["left_caption"], r["left_names"]),
                _names(r["right_caption"], r["right_names"]),
                (r["left_birth_date"], r["left_nationality"]),
                (r["right_birth_date"], r["right_nationality"]),
            )
        )
    rows.sort(key=lambda p: p.pair_id)
    return rows


def _names(caption: str, names: list[str]) -> list[str]:
    out = [caption] + [n for n in names if n != caption]
    return out[:NAMES_CAP]


def pair_records(pairs: list[PairRow]) -> tuple[list[dict], list[dict]]:
    """Splink 입력: 쌍의 양쪽 이름마다 레코드 하나 + pair_id."""
    left, right = [], []
    for p in pairs:
        for i, n in enumerate(p.left):
            rec = prep.record(f"{p.pair_id}|L{i}", "L", n, *p.left_meta)
            left.append({**rec, "pair_id": p.pair_id})
        for i, n in enumerate(p.right):
            rec = prep.record(f"{p.pair_id}|R{i}", "R", n, *p.right_meta)
            right.append({**rec, "pair_id": p.pair_id})
    return left, right


def fuzzy_pairs(pairs: list[PairRow]) -> dict[int, float]:
    return {p.pair_id: max(fuzzy.score(a, b) for a in p.left for b in p.right) for p in pairs}


def prf(pairs: list[PairRow], scores: dict[int, float], threshold: float) -> dict[str, float]:
    """정밀도·재현율·F1·F2(재현율을 2배로 치는 점수). scores에 없는 쌍은 점수 0."""
    tp = fp = fn = 0
    for p in pairs:
        predicted = scores.get(p.pair_id, 0.0) >= threshold
        tp += predicted and p.positive
        fp += predicted and not p.positive
        fn += (not predicted) and p.positive
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    f2 = 5 * precision * recall / (4 * precision + recall) if precision + recall else 0.0
    return {
        "precision": precision, "recall": recall, "f1": f1, "f2": f2, "tp": tp, "fp": fp, "fn": fn
    }  # fmt: skip


def planted_recall(
    planted: list[dict], scores: dict[tuple[str, str], float], threshold: float
) -> dict[str, tuple[int, int]]:
    """변형별 (잡힌 수, 심은 수). scores는 (customer_id, sanction_id) → 점수."""
    out: dict[str, list[int]] = {}
    for r in planted:
        hit, total = out.setdefault(r["variant"], [0, 0])
        caught = scores.get((r["customer_id"], r["sanction_id"]), 0.0) >= threshold
        out[r["variant"]] = [hit + caught, total + 1]
    out["전체"] = [sum(v[0] for v in out.values()), sum(v[1] for v in out.values())]
    return {k: (v[0], v[1]) for k, v in out.items()}


def fuzzy_planted(planted: list[dict], sanction_names: dict[str, list[str]]) -> dict:
    """심은 고객 이름 vs 제 엔티티의 이름들 중 최고 점수(정답 엔티티만 보므로 재현율 상한)."""
    return {
        (r["customer_id"], r["sanction_id"]): max(
            (fuzzy.score(r["planted_name"], n) for n in sanction_names.get(r["sanction_id"], [])),
            default=0.0,
        )
        for r in planted
    }


def outside_rate(hits: set[str], customers: list[str], planted: set[str]) -> tuple[int, int]:
    """심지 않은 고객 중 매치 난 수 / 심지 않은 고객 수. 낮아야 한다(정답지 밖이라 정밀도 아님)"""
    outside = [c for c in customers if c not in planted]
    return sum(c in hits for c in outside), len(outside)
