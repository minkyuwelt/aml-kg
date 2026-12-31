"""STR 3중 지표를 경보 여러 건에 잰다(ADR 0009 3항의 "평가 세트 20건"). 라벨은 읽지 않는다.

고르는 규칙(결과를 보기 전에 고정): 기본 모델의 🔴·🟡 경보를 (계좌, 날짜)로 정렬한 뒤 시드 0으로
구간마다 같은 수를 뽑는다. 조사관이 여는 경보가 이 두 구간이다(🟢는 자동 종결이라 초안이 없다).
경보 하나를 끝낼 때마다 결과 한 줄을 파일에 붙여, 끊겨도 --resume으로 남은 경보만 돈다.
결과 파일은 모델마다 하나(ADR 0033): 같은 20건을 모델만 바꿔 재고 compare()로 나란히 본다.
"""

import json
import random
import re
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc

from aml_kg.agent import metrics
from aml_kg.agent.facts import Fact

N = 20
SEED = 0
TIERS = ("red", "yellow")
RESULT_DIR = Path("data/agent/str_metrics")  # 모델마다 파일 하나, 경보 한 건 = 한 줄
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


def result_path(model: str, tag: str = "") -> Path:
    """서버가 알려 준 모델 이름(경로일 수도 있다) → 결과 파일. tag는 같은 모델을 한 번 더 잴 때."""
    name = re.sub(r"[^A-Za-z0-9.-]+", "_", Path(model).name.removesuffix(".gguf"))
    return RESULT_DIR / f"{name}{'.' + tag if tag else ''}.jsonl"


def measure(facts: list[Fact], draft: metrics.Regenerate, counterfactual: bool) -> dict:
    """경보 하나: 초안 1회(검사·저장 없이) → 지표 셋의 (분자, 분모)와 초안 본문."""
    t0 = time.time()
    body = draft(facts)
    out = {
        "body": body,
        "seconds": round(time.time() - t0, 1),
        "facts": len(facts),
        "evidence": [[f.id, f.text] for f in facts],  # 채점을 고치면 다시 셀 수 있게
        **score(body, facts),
    }
    if counterfactual:
        out["counterfactual"] = _pair(metrics.counterfactual(body, facts, draft))
    return out


def score(body: str, facts: list[Fact]) -> dict:
    """초안과 근거만으로 정해지는 값(모델을 다시 부르지 않는다)."""
    checks = metrics.evidence_support(body, facts)
    return {
        "numbers": len(metrics.numbers(body)),
        "validity": _pair(metrics.citation_validity(body, facts)),
        "support": _pair(metrics.support_ratio(checks)),
        "unsupported": [[", ".join(c.missing), c.sentence] for c in checks if c.missing],
    }


def rescore(path: Path) -> int:
    """저장된 초안·근거로 유효율·지지율을 다시 센다(반사실은 그대로). 바뀐 줄 수를 돌려준다."""
    rows = load(path)
    new = [r | score(r["body"], [Fact(i, "", t) for i, t in r["evidence"]]) for r in rows]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new))
    tmp.replace(path)
    return sum(a != b for a, b in zip(rows, new, strict=True))


def _pair(r: metrics.Ratio) -> list[int]:
    return [r.hit, r.total]


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append(row: dict, path: Path) -> None:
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


def compare(directory: Path = RESULT_DIR) -> list[dict]:
    """결과 파일마다 한 줄: 지표 셋 + 초안의 양(문장·숫자)과 속도. 같은 경보를 쟀는지도 표시."""
    files = sorted(directory.glob("*.jsonl"))
    keys = {f: {(r["account"], r["date"]) for r in load(f)} for f in files}
    common = set.intersection(*keys.values()) if files else set()
    out = []
    for f in files:
        rows = load(f)
        n = max(len(rows), 1)
        out.append(
            {
                "name": f.stem,
                "model": rows[0].get("model", "") if rows else "",
                "alerts": len(rows),
                "same_alerts": keys[f] == common,
                "empty": sum(not r["body"] for r in rows),
                "sentences": sum(r["support"][1] for r in rows) / n,
                "numbers": sum(r["numbers"] for r in rows) / n,
                "seconds": sum(r["seconds"] for r in rows) / n,
                **summarize(rows)["전체"],
            }
        )
    return out
