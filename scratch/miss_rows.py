"""못 잡은 사건들이 특징 표의 같은 (계좌, 날짜) 줄을 함께 쓰는지,
그 줄을 두 모델이 몇 등으로 보는지 센다. 읽기 전용(창고에 아무것도 쓰지 않는다). 학습하지 않는다.
인자: 사건 번호들(기본은 make eval-misses의 9개)."""

import sys

import numpy as np
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.detect import labels

EVENTS = [int(v) for v in sys.argv[1:]] or [287, 310, 312, 301, 335, 286, 305, 280, 291]
MODELS = ("xgb_gnn", "xgb_graph")
BUDGET = 4300

days = labels.laundering_keys()
days = days.filter(pc.is_valid(days["pattern_id"]))
on_row: dict[tuple, list[int]] = {}
for r in days.to_pylist():
    on_row.setdefault((r["account"], str(r["day"])), []).append(r["pattern_id"])

a = lake.read("aml", "alerts")
score: dict[str, dict[tuple, float]] = {}
ranked: dict[str, np.ndarray] = {}
for m in MODELS:
    t = a.filter(pc.equal(a["model"], m))
    keys = zip(t["account"].to_pylist(), map(str, t["alert_date"].to_pylist()), strict=True)
    score[m] = dict(zip(keys, t["score"].to_pylist(), strict=True))
    ranked[m] = np.sort(np.array(t["score"].to_pylist()))
    cut = ranked[m][-min(BUDGET, len(ranked[m]))]
    print(f"{m}: 경보 {len(ranked[m]):,}건 · 예산 {BUDGET:,}등의 점수 {cut:.4f}")


def rank_of(m: str, s: float) -> int:
    return len(ranked[m]) - int(np.searchsorted(ranked[m], s, side="right")) + 1


def cell(m: str, key: tuple) -> str:
    s = score[m].get(key)
    if s is None:
        return f"{'경보 없음':>16s}"
    rank = rank_of(m, s)
    return f"{s:.4f} {rank:>7,}등{'✔' if rank <= BUDGET else ' '}"


print(f"\n== 사건별 줄. 점수·등수는 {' | '.join(MODELS)} 순서. ✔ = 예산({BUDGET:,}등) 안")
for p in EVENTS:
    rows = sorted(k for k, ps in on_row.items() if p in ps)
    print(f"-- 사건 {p}: 줄 {len(rows)}개")
    for k in rows:
        others = sorted(set(on_row[k]) - {p})
        print(f"   {k[0]:22s} {k[1]} | " + " | ".join(cell(m, k) for m in MODELS)
              + (f" | 같은 줄을 쓰는 사건 {others}" if others else ""))

print("\n== 요약: 사건의 최고 점수 줄이 예산 안인가")
for p in EVENTS:
    rows = [k for k, ps in on_row.items() if p in ps]
    out = []
    for m in MODELS:
        have = [score[m][k] for k in rows if k in score[m]]
        rank = rank_of(m, max(have)) if have else None
        mark = "경보 없음" if rank is None else f"{rank:,}등" + ("✔" if rank <= BUDGET else "")
        out.append(f"{m} {mark}")
    print(f"사건 {p}: " + " · ".join(out))
