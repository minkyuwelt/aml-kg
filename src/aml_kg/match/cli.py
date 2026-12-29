"""매칭 CLI. 예: uv run aml-match run --check (make match-check)

run --check   입력 표 세 개의 행 수와 정규화 예 3줄(쓰지 않음)
run --sample  고객 앞 1만 명으로 학습·예측까지, 시간과 전체 예상(쓰지 않음)
run           전체 → aml.name_matches 덮어쓰기 + data/match/model.json
run --learned 설계값 m 대신 learn이 만든 data/match/m.json으로(ADR 0020)
learn         Pairs 학습 표본의 양성 쌍에서 m을 세어 data/match/m.json에 저장
eval          두 정답지(Pairs 표본, 심은 300)로 rapidfuzz vs Splink 표. run 뒤에
"""

import random
import time
from typing import Annotated

import pyarrow as pa
import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.match import evaluate, fuzzy, model, prep

SAMPLE_CUSTOMERS = 10_000
app = typer.Typer(add_completion=False)
console = Console()
Check = Annotated[bool, typer.Option("--check", help="입력 점검만")]
Sample = Annotated[bool, typer.Option("--sample", help="고객 1만 명만, 쓰지 않음")]
Learned = Annotated[bool, typer.Option("--learned", help="학습한 m(data/match/m.json) 사용")]


def _table(title: str, rows: dict) -> Table:
    t = Table(title=title)
    t.add_column("항목")
    t.add_column("값", justify="right")
    for k, v in rows.items():
        t.add_row(str(k), f"{v:,}" if isinstance(v, int) else str(v))
    return t


def _inputs(limit: int = 0) -> tuple[list[dict], list[dict]]:
    cust = lake.read("aml", "kyc_customers")
    cust = cust.sort_by("entity_id").slice(0, limit) if limit else cust
    return prep.customers(cust), prep.sanctions(
        lake.read("aml", "sanctions"), lake.read("aml", "sanction_names")
    )


@app.callback()
def main() -> None:
    """제재 이름 매칭(ADR 0019)."""


@app.command("run")
def run_cmd(check_only: Check = False, sample: Sample = False, learned: Learned = False) -> None:
    """Splink 학습·예측 → aml.name_matches. stream 프로필."""
    t0 = time.time()
    customers, sanctions = _inputs(SAMPLE_CUSTOMERS if sample else 0)
    rows = {"고객(kyc_customers)": len(customers), "제재 이름(별칭 포함)": len(sanctions)}
    rows["엔티티"] = len({s["entity_id"] for s in sanctions})
    for r in customers[:3]:
        rows[f"예 {r['name']}"] = (
            f"{r['name_norm']} / {r['name_sorted']} / {r['first3']}·{r['last3']}"
        )
    console.print(_table("사전 점검", rows))
    if check_only:
        return console.print(
            "[green]OK[/]" if customers and sanctions else "[red]입력 표가 비었다[/]"
        )
    with console.status("Splink 설정·예측 중"):
        m = model.train(customers, sanctions, model.load_m() if learned else model.DESIGN_M)
        table = model.to_table(model.predict(m))
    _finish(m, table, len(customers), sample, time.time() - t0)


def _finish(m: model.Matcher, table: pa.Table, n: int, sample: bool, secs: float) -> None:
    prob = table["probability"].to_pylist()
    rows = {
        "학습(초)": f"{m.train_seconds:.1f}",
        f"쌍(확률 ≥ {model.BORDER[0]})": table.num_rows,
        f"매치(확률 ≥ {model.MATCH_PROB})": sum(p >= model.MATCH_PROB for p in prob),
        f"경계 {model.BORDER[0]}~{model.BORDER[1]}": sum(
            model.BORDER[0] <= p < model.BORDER[1] for p in prob
        ),
        "매치 고객 수": len(
            {r["customer_id"] for r in table.to_pylist() if r["probability"] >= model.MATCH_PROB}
        ),
    }
    if sample:
        total = lake.read("aml", "kyc_customers", columns=("entity_id",)).num_rows
        rows["전체 예상(분)"] = f"{secs * total / n / 60:.1f}"
    else:
        rows["aml.name_matches"] = lake.overwrite(lake.catalog(), "aml", "name_matches", table)
        rows["모델"] = str(model.save(m))
    console.print(_table(f"끝 검증 ({secs:,.1f}s{', 표본' if sample else ''})", rows))
    console.print("[green]통과[/]" if table.num_rows else "[red]미달: 쌍이 하나도 없다[/]")
    if not sample:
        console.print("채점: make match-eval")


@app.command("learn")
def learn_cmd() -> None:
    """Pairs 학습 표본(평가 표본과 안 겹침)의 양성 쌍에서 m을 센다 → data/match/m.json."""
    t0 = time.time()
    pairs = evaluate.train_pairs(lake.read("eval", "sanction_pairs"))
    positives = {p.pair_id for p in pairs if p.positive}
    left, right = evaluate.pair_records(pairs)
    learned = model.learn_m(model.train(*_inputs()), left, right, positives)
    t = Table(
        title=f"m 학습: Pairs {len(pairs):,}쌍 중 양성 {len(positives):,} ({time.time() - t0:.1f}s)"
    )
    for c in ("수준", "설계값", "학습값"):
        t.add_column(c, justify="right")
    texts = model.LEVEL_TEXT["name"]
    names = [texts[i] for i in range(len(model.NAME_M) - 1, -1, -1)] + ["생년 일치", "국적 일치"]
    design, new = model.DESIGN_M, learned
    for label, a, b in zip(
        names,
        (*design.name, design.birth, design.nat),
        (*new.name, new.birth, new.nat),
        strict=True,
    ):
        t.add_row(label, f"{a:.3f}", f"{b:.3f}")
    console.print(t)
    console.print(
        f"[green]OK[/] {model.save_m(learned)} · 다음: make match-learned → make match-eval"
    )


@app.command("eval")
def eval_cmd() -> None:
    """정답지 둘로 rapidfuzz vs Splink. aml.name_matches와 data/match/model.json이 있어야 한다."""
    t0 = time.time()
    matches = lake.read("aml", "name_matches").to_pylist()
    planted = lake.read("eval", "planted_matches").to_pylist()
    names = lake.read("aml", "sanction_names").to_pylist()
    by_entity: dict[str, list[str]] = {}
    for r in names:
        by_entity.setdefault(r["entity_id"], []).append(r["name"])
    splink_scores = {(r["customer_id"], r["sanction_id"]): r["probability"] for r in matches}
    t1 = time.time()
    fuzzy_scores = evaluate.fuzzy_planted(planted, by_entity)
    console.print(_planted_table(planted, splink_scores, fuzzy_scores))
    console.print(_outside_table(matches, planted, [r["name"] for r in names]))
    console.print(_pairs_table(time.time() - t1))
    console.print(f"[green]OK[/] {time.time() - t0:,.1f}s")


def _planted_table(planted: list[dict], splink_scores: dict, fuzzy_scores: dict) -> Table:
    t = Table(title="심은 300명 재현율(변형별 잡힌/심은)")
    cols = {
        f"Splink ≥ {model.MATCH_PROB}": evaluate.planted_recall(
            planted, splink_scores, model.MATCH_PROB
        ),
        f"Splink ≥ {model.BORDER[0]}": evaluate.planted_recall(
            planted, splink_scores, model.BORDER[0]
        ),
        f"rapidfuzz ≥ {fuzzy.FUZZ_MIN}": evaluate.planted_recall(
            planted, fuzzy_scores, fuzzy.FUZZ_MIN
        ),
    }
    t.add_column("변형")
    for c in cols:
        t.add_column(c, justify="right")
    for v in sorted(next(iter(cols.values()))):
        t.add_row(v, *(f"{hit}/{tot}" for hit, tot in (col[v] for col in cols.values())))
    return t


def _outside_table(matches: list[dict], planted: list[dict], all_names: list[str]) -> Table:
    name_of = {r["entity_id"]: r["name"] for r in lake.read("aml", "kyc_customers").to_pylist()}
    customers = sorted(name_of)
    planted_ids = {r["customer_id"] for r in planted}
    hits = {r["customer_id"] for r in matches if r["probability"] >= model.MATCH_PROB}
    sp = evaluate.outside_rate(hits, customers, planted_ids)
    sample = random.Random(evaluate.SEED).sample(
        [c for c in customers if c not in planted_ids], evaluate.OUTSIDE_SAMPLE
    )
    index = fuzzy.Index(all_names)
    t2 = time.time()
    fz_hits = {c for c in sample if index.best(name_of[c])[1] >= fuzzy.FUZZ_MIN}
    fz_label = f"rapidfuzz ≥ {fuzzy.FUZZ_MIN} (표본 {len(sample)}명, {time.time() - t2:.0f}s)"
    rows = {
        f"Splink ≥ {model.MATCH_PROB} (전수)": f"{sp[0]} / {sp[1]}",
        fz_label: f"{len(fz_hits)} / {len(sample)}",
    }
    return _table("심지 않은 고객 중 매치(낮아야)", rows)


def _pairs_table(fuzzy_planted_secs: float) -> Table:
    pairs = evaluate.sample_pairs(lake.read("eval", "sanction_pairs"))
    left, right = evaluate.pair_records(pairs)
    m = model.load(left[:2], right[:2])
    t0 = time.time()
    sp = model.score_pairs(m, left, right)
    t_sp = time.time() - t0
    t0 = time.time()
    fz = evaluate.fuzzy_pairs(pairs)
    t_fz = time.time() - t0
    positives = sum(p.positive for p in pairs)
    t = Table(title=f"OpenSanctions Pairs 표본 {len(pairs):,}쌍(positive {positives:,})")
    for c in ("방법", "정밀도", "재현율", "F1", "F2", "초"):
        t.add_column(c, justify="right")
    for name, r, secs in (
        (f"Splink ≥ {model.MATCH_PROB}", evaluate.prf(pairs, sp, model.MATCH_PROB), t_sp),
        (f"rapidfuzz ≥ {fuzzy.FUZZ_MIN}", evaluate.prf(pairs, fz, fuzzy.FUZZ_MIN), t_fz),
    ):
        cells = [f"{r[k]:.3f}" for k in ("precision", "recall", "f1", "f2")]
        t.add_row(name, *cells, f"{secs:.1f}")
    return t
