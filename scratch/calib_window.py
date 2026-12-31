"""보정 사건의 최고 점수를 '보정 기간 안의 경보만'으로 볼 때와 '사건 전체'로 볼 때를 나란히 센다.
읽기 전용(창고에 아무것도 쓰지 않는다). 학습하지 않으므로 1분 안에 끝난다."""

import numpy as np
import pyarrow.compute as pc

from aml_kg import lake
from aml_kg.detect import labels, tiers
from aml_kg.eval.split import CHECK_START, EVAL_START

E, C = EVAL_START.date(), CHECK_START.date()
days = labels.laundering_keys()
days = days.filter(pc.is_valid(days["pattern_id"]))
a = lake.read("aml", "alerts")
gnn, graph = (a.filter(pc.equal(a["model"], m)) for m in ("xgb_gnn", "xgb_graph"))
judge = tiers.judged(gnn, graph)

span = days.group_by("pattern_id").aggregate([("day", "min"), ("day", "max")]).to_pylist()
first = {r["pattern_id"]: r["day_min"] for r in span}
last = {r["pattern_id"]: r["day_max"] for r in span}
inside = tiers.event_best(tiers.between(judge, E, C), days)
whole = tiers.event_best(judge, days)
check = tiers.check_events(days)


def kind(p: int) -> str:
    head = "학습 기간에 시작" if first[p] < E else "보정 기간에 시작"
    return f"{head}, {'확인 기간까지 이어짐' if last[p] >= C else '보정 기간에 끝'}"


print(f"== 1. 보정 사건 {len(inside)}개의 종류 (보정 기간 {E} ~ {C} 전날)")
for k in sorted({kind(p) for p in inside}):
    ps = [p for p in inside if kind(p) == k]
    low = sum(whole[p] > inside[p] for p in ps)
    print(f"{k}: {len(ps)}개 · 그중 기간 밖 경보가 더 높은 사건 {low}개")

print("\n== 2. 보정 기간 안 최고 점수가 낮은 10개")
for p in sorted(inside, key=inside.get)[:10]:
    print(f"사건 {p}: 안 {inside[p]:.4f} · 전체 {whole[p]:.4f} · {first[p]} ~ {last[p]} · {kind(p)}")

score = judge["score"].to_numpy()
print("\n== 3. GREEN을 정하는 방법별 결과 (확인 사건 놓침은 0이어야 한다)")
for name, best in (("지금: 보정 기간 안 경보만", inside), ("바꾼다면: 사건 전체 경보", {p: whole[p] for p in inside})):
    low3 = sorted(best.items(), key=lambda kv: kv[1])[:3]
    green = low3[0][1] * (1 - tiers.MARGIN)
    caught = set(tiers.event_best(judge.filter(pc.greater_equal(judge["score"], green)), days))
    print(f"{name}: 최저 3개 {[(p, round(s, 4)) for p, s in low3]} · GREEN {green:.4f}"
          f" · 🟢 {np.mean(score < green):.1%} · 확인 사건 {len(check)}개 중 놓침 {len(check - caught)}"
          f" · 센 여유 {1 - low3[0][1] / low3[1][1]:.3f}")
