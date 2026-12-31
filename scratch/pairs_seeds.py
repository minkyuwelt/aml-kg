"""Pairs 정답지에서 1만 쌍을 다르게 열 번 뽑아 Splink와 rapidfuzz의 F1 차이가 흔들리는 폭을 센다.
읽기 전용(창고에 아무것도 쓰지 않는다). 다시 학습하지 않고 저장된 가중치(model.json)를 읽는다.
시드 0이 make match-eval의 표본이다. 기준(Splink F1 >= rapidfuzz F1, ADR 0019)은 바꾸지 않는다."""

import random
import time

from aml_kg import lake
from aml_kg.match import evaluate, fuzzy, model

SEEDS = range(10)
N = evaluate.PAIRS_SAMPLE
t0 = time.time()
rows = evaluate._eligible(lake.read("eval", "sanction_pairs"))
samples = {s: random.Random(s).sample(rows, min(N, len(rows))) for s in SEEDS}
union = list({p.pair_id: p for ps in samples.values() for p in ps}.values())
print(f"조건에 맞는 쌍 {len(rows):,} · 시드 {len(SEEDS)}개 표본의 합집합 {len(union):,}쌍")

left, right = evaluate.pair_records(union)
sp = model.score_pairs(model.load(left[:2], right[:2]), left, right)
print(f"Splink 채점 끝 · {time.time() - t0:.0f}s")
fz = evaluate.fuzzy_pairs(union)
print(f"rapidfuzz 채점 끝 · {time.time() - t0:.0f}s")

print("\n시드   양성 | Splink 정밀 재현 F1    | rapidfuzz 정밀 재현 F1 | F1 차이")
diffs = []
for s, pairs in samples.items():
    a = evaluate.prf(pairs, sp, model.MATCH_PROB)
    b = evaluate.prf(pairs, fz, fuzzy.FUZZ_MIN)
    diffs.append(a["f1"] - b["f1"])
    print(
        f"{s:>4d} {sum(p.positive for p in pairs):>6,} | "
        f"{a['precision']:.3f} {a['recall']:.3f} {a['f1']:.4f}     | "
        f"{b['precision']:.3f} {b['recall']:.3f} {b['f1']:.4f}     | {diffs[-1]:+.4f}"
    )
wins = sum(d >= 0 for d in diffs)
print(
    f"\nF1 차이(Splink − rapidfuzz): 최소 {min(diffs):+.4f} · 평균 {sum(diffs) / len(diffs):+.4f}"
    f" · 최대 {max(diffs):+.4f} · Splink가 같거나 높은 시드 {wins}/{len(diffs)}"
)

print("\n== 합집합에서 두 방법이 갈리는 쌍")
hit_s = {p.pair_id for p in union if sp.get(p.pair_id, 0.0) >= model.MATCH_PROB}
hit_f = {p.pair_id for p in union if fz.get(p.pair_id, 0.0) >= fuzzy.FUZZ_MIN}
for name, want in (("진짜 쌍(양성)", True), ("남남 쌍(음성)", False)):
    ids = {p.pair_id for p in union if p.positive == want}
    print(
        f"{name} {len(ids):,}: 둘 다 잡음 {len(ids & hit_s & hit_f):,}"
        f" · Splink만 {len((ids & hit_s) - hit_f):,} · rapidfuzz만 {len((ids & hit_f) - hit_s):,}"
        f" · 둘 다 안 잡음 {len(ids - hit_s - hit_f):,}"
    )
