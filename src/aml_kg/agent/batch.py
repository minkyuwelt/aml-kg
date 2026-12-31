"""STR 3중 지표를 경보 여러 건에 잰다(ADR 0009 3항의 "평가 세트 20건"). 라벨은 읽지 않는다.

고르는 규칙(결과를 보기 전에 고정): 기본 모델의 🔴·🟡 경보를 (계좌, 날짜)로 정렬한 뒤 시드 0으로
구간마다 같은 수를 뽑는다. 조사관이 여는 경보가 이 두 구간이다(🟢는 자동 종결이라 초안이 없다).
경보 하나를 끝낼 때마다 결과 한 줄을 파일에 붙여, 끊겨도 --resume으로 남은 경보만 돈다.
"""

import json
import random
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from aml_kg.agent import metrics
from aml_kg.agent.facts import Fact

N = 20
SEED = 0
TIERS = ("red", "yellow")
RESULT_PATH = Path("data/agent/str_metrics.jsonl")  # 경보 한 건 = 한 줄
RATIOS = ("validity", "support", "counterfactual")


def pick(alerts: pa.Table, n: int = N, seed: int = SEED) -> list[tuple[str, str, str]]:
    """(계좌, 날짜, 구간) n건. 구간마다 n // 2건씩, 순서는 🔴 먼저."""
    out = []
    for tier in TIERS:
        rows = alerts.filter(pc.equal(alerts["tier"], tier))
        keys = sorted(
            zip(rows["account"].to_pylist(), map(str, rows["alert_date"].to_pylist()), strict=True)
        )
        chosen = random.Random(seed).sample(keys, min(n // len(TIERS), len(keys)))
        out += [(a, d, tier) for a, d in sorted(chosen)]
    return out


def measure(facts: list[Fact], draft: metrics.Regenerate, counterfactual: bool) -> dict:
    """경보 하나: 초안 1회(검사·저장 없이) → 지표 셋의 (분자, 분모)와 초안 본문."""
    body = draft(facts)
    checks = metrics.evidence_support(body, facts)
    out = {
        "body": body,
        "facts": len(facts),
        "validity": _pair(metrics.citation_validity(body, facts)),
        "support": _pair(metrics.support_ratio(checks)),
        "unsupported": [c.sentence for c in checks if c.missing],
    }
    if counterfactual:
        out["counterfactual"] = _pair(metrics.counterfactual(body, facts, draft))
    return out


def _pair(r: metrics.Ratio) -> list[int]:
    return [r.hit, r.total]


def load(path: Path = RESULT_PATH) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append(row: dict, path: Path = RESULT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def summarize(rows: list[dict]) -> dict[str, dict[str, metrics.Ratio]]:
    """구간별·전체로 분자와 분모를 각각 더한다(경보별 비율의 평균이 아니다)."""
    out: dict[str, dict[str, metrics.Ratio]] = {}
    for group in (*TIERS, "전체"):
        part = [r for r in rows if group == "전체" or r["tier"] == group]
        have = {k: [r[k] for r in part if k in r] for k in RATIOS}
        out[group] = {
            k: metrics.Ratio(sum(v[0] for v in vs), sum(v[1] for v in vs)) for k, vs in have.items()
        }
    return out
