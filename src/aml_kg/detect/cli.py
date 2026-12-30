"""탐지 CLI. 예: uv run aml-detect xgb --sample (make detect-sample)

xgb  XGBoost. --no-graph면 11열(xgb_tabular), 기본은 그래프 2열 추가(xgb_graph, 기준선).
     --garg면 GARG 17열까지(xgb_garg, 비교군), --gnn이면 GNN 33열까지(xgb_gnn, 기본 모델, ADR 0013).
garg GARG-AML식 모양 특징 17열 → Neo4j Account.garg_* (ADR 0012). --check / --sample / --resume
gnn  GraphSAGE 임베딩 32열 + 계좌 점수 → Neo4j Account.gnn_* (ADR 0013). --check/--sample/--resume
     seed만 다른 GNN 3개를 따로 저장하고, xgb --gnn이 GNN마다 학습한 점수를 평균(ADR 0031)
     --check   특징 표·라벨·Neo4j 속성 수만 보고 끝(쓰지 않음)
     --sample  앞 10만 행으로 학습·점수까지, alerts에는 쓰지 않음
rules 규칙 Cypher 4개(CYCLE·FAN_OUT·FAN_IN·GATHER_SCATTER) → aml.alerts model=rules (ADR 0016).
     --check 평가 기간 간선 수만, --sample 계좌 1만 개로 규칙별 시간·적중 수(쓰지 않음)
gnn-stop GNN을 멈출 에폭을 학습 기간 안의 검증 계좌로 센다(ADR 0023). --check/--sample/--resume.
     seed 5개 × 1,000에폭의 검증 AP 곡선 → data/gnn/stop.json. Neo4j·경보 표는 건드리지 않는다.
gnn-stop-eval 고른 에폭 고정으로 seed 5개를 다시 학습해 평가 기간에서 채점(ADR 0023 6항).
     후보(seed 0)만 aml.alerts model=xgb_gnn_stop으로 쓴다. Neo4j gnn_*·xgb_gnn 경보는 그대로.
tune XGBoost 설정값을 학습 기간 안의 검증 구간에서 고른다(ADR 0021). --check/--sample/--resume.
     고른 값은 data/detect/params.json, `xgb --tuned`가 읽어 model 이름에 _tuned를 붙여 쓴다.
tiers aml.alerts의 tier를 코드 상수 경계(detect/tiers.py BOUNDS)로 채운다(ADR 0011).
     --fit     보정 기간에서 경계값을 계산해 출력만(BOUNDS에 옮겨 적는 값). 쓰지 않음
     기본 모델의 🟢는 기준선(xgb_graph)과 둘 다 GREEN 아래일 때만(tiers.SECOND, ADR 0022)
"""

import json
import time
from typing import Annotated

import pyarrow as pa
import pyarrow.compute as pc
import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from aml_kg import lake
from aml_kg.detect import data, garg, labels, rules, tiers, tune, xgb
from aml_kg.eval.split import CHECK_START, DEFAULT_MODEL, EVAL_START, MAIN_BUDGET
from aml_kg.graph import store

app = typer.Typer(add_completion=False)
console = Console()
Check = Annotated[bool, typer.Option("--check", help="입력 점검만")]
Sample = Annotated[bool, typer.Option("--sample", help="앞 10만 행, 쓰지 않음")]
Graph = Annotated[
    bool, typer.Option("--graph/--no-graph", help="Neo4j pagerank·커뮤니티 크기 포함")
]
Fit = Annotated[bool, typer.Option("--fit", help="보정 기간에서 경계값 계산·출력만")]
Garg = Annotated[bool, typer.Option("--garg", help="GARG 17열 추가(xgb_garg). --graph 필요")]
Resume = Annotated[bool, typer.Option("--resume", help="data/<명령> 체크포인트에서 이어서")]
Gnn = Annotated[bool, typer.Option("--gnn", help="GNN 33열 추가(xgb_gnn). --graph 필요")]
Tuned = Annotated[bool, typer.Option("--tuned", help="tune이 고른 설정으로(model 이름 + _tuned)")]
ModelName = Annotated[str, typer.Option("--model", help="aml.alerts의 model")]
SAMPLE_ROWS = 100_000


def _means(score, y) -> str:
    """평가 기간 라벨별 평균 점수. 라벨 1이 없으면 '-'."""
    one = f"{score[y == 1].mean():.3f}" if (y == 1).any() else "-"
    return f"{one} / {score[y == 0].mean():.3f}"


def _table(title: str, rows: dict) -> Table:
    t = Table(title=title)
    t.add_column("항목")
    t.add_column("값", justify="right")
    for k, v in rows.items():
        t.add_row(
            str(k), f"{v:,}" if isinstance(v, int) else f"{v:.4f}" if isinstance(v, float) else v
        )
    return t


@app.callback()
def main() -> None:
    """특징 표 + 라벨 → 모델 → aml.alerts. stream(창고) 프로필, --graph면 graph 프로필도."""


@app.command("xgb")
def xgb_cmd(
    check_only: Check = False, sample: Sample = False, graph: Graph = True,
    with_garg: Garg = False, with_gnn: Gnn = False, tuned: Tuned = False,
) -> None:  # fmt: skip
    """XGBoost로 평가 기간 (계좌, 날짜) 점수를 매겨 aml.alerts에 쓴다. make features 뒤에."""
    t0 = time.time()
    if (with_garg or with_gnn) and not graph:
        raise SystemExit("--garg/--gnn은 --graph와 함께")
    if with_garg and with_gnn:
        raise SystemExit("--garg와 --gnn은 하나만(모델마다 비교군 하나)")
    name = (
        "xgb_gnn"
        if with_gnn
        else "xgb_garg"
        if with_garg
        else "xgb_graph"
        if graph
        else "xgb_tabular"
    ) + ("_tuned" if tuned else "")
    params = tune.load_params() if tuned else None
    with console.status("특징 표·라벨 읽는 중"):
        m = data.load(graph, SAMPLE_ROWS if sample else 0, with_garg, with_gnn)
        laundering = labels.laundering_keys()
        y = labels.attach(m.keys, laundering)
    is_eval = m.is_eval
    views = data.gnn_members(m) if with_gnn else [m]  # GNN seed마다 한 벌(ADR 0031)
    info = {
        "모델": name, "행(학습 / 평가)": f"{(~is_eval).sum():,} / {is_eval.sum():,}",
        "라벨 1(학습 / 평가)": f"{int(y[~is_eval].sum()):,} / {int(y[is_eval].sum()):,}",
        "특징 열": len(views[0].columns),
        "설정": json.dumps(params) if params else "기본(xgb.PARAMS)",
        "평균하는 모델 수(XGBoost seed × GNN seed)": f"{xgb.SEEDS} × {len(views)}",
        "특징 표에 없는 세탁 사건": labels.unreachable_patterns(m.keys, laundering),
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if check_only:
        return console.print("[green]OK[/]")
    with console.status("학습 중"):
        parts = [(xgb.fit(v.x[~is_eval], y[~is_eval], params), v) for v in views]
    out = xgb.mean_alerts(parts, name, xgb.tx_snapshot_id())
    score = out["score"].to_numpy()
    rows = {
        "경보 행 = 평가 행": f"{out.num_rows:,} = {int(is_eval.sum()):,}",
        "점수 범위": f"{score.min():.3f} ~ {score.max():.3f}",
        "평균 점수(라벨 1 / 0)": _means(score, y[is_eval]),
    }
    models = [one for fitted, _ in parts for one in fitted]
    top = list(xgb.importance(models, views[0].columns).items())[:5]
    rows["중요도 상위 5(gain)"] = ", ".join(f"{k} {v:,.0f}" for k, v in top)
    if not sample:
        rows["aml.alerts"] = xgb.publish(out, name)
    console.print(_table(f"끝 검증 ({time.time() - t0:,.1f}s{', 표본' if sample else ''})", rows))
    ok = out.num_rows == int(is_eval.sum()) > 0 and 0 <= score.min() <= score.max() <= 1
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    if not sample:
        console.print(f"채점: make eval-hit A=--model={name}")
    raise typer.Exit(0 if ok else 1)


def _marked(title: str, cols: tuple, rows: list[tuple], chosen: int) -> Table:
    """오른쪽 정렬 표. chosen 번째 줄 끝에 '← 선택'."""
    t = Table(title=title)
    for col in (*cols, ""):
        t.add_column(col, justify="right")
    for i, row in enumerate(rows):
        t.add_row(*(str(v) for v in row), "← 선택" if i == chosen else "")
    return t


def _tune_trials(m, y, fit, valid, score_valid, sample: bool, resume: bool) -> list[dict]:
    """격자(+지금 설정)를 돌려 설정마다 체크포인트. 표본은 학습 행 10분의 1·설정 3개."""
    grid = [(tune.BASELINE, {})] + [(tune.label(g), g) for g in tune.GRID]
    grid, step = (grid[:3], 10) if sample else (grid, 1)
    path = tune.TRIALS.with_suffix(".sample.jsonl") if sample else tune.TRIALS
    if not resume and path.exists():
        path.unlink()
    done = {tr["name"] for tr in tune.load_trials(path)}
    with Progress(console=console) as bar:
        for name, params in bar.track(grid, description="설정"):
            if name in done:
                continue
            r = tune.run_trial(
                params, (m.x[fit][::step], y[fit][::step]), (m.x[valid], y[valid]),
                early_stop=name != tune.BASELINE,
            )  # fmt: skip
            tune.save_trial(
                {"name": name, "params": params, "hit": score_valid(r.pop("score")), **r}, path
            )
    return tune.load_trials(path)


@app.command("tune")
def tune_cmd(check_only: Check = False, sample: Sample = False, resume: Resume = False) -> None:
    """학습 기간을 앞(학습)·뒤(검증)로 나눠 설정 격자를 돌리고 가장 나은 것을 params.json에."""
    t0 = time.time()
    with console.status("특징 표·라벨 읽는 중"):
        m = data.load(with_graph=True)  # 13열. GNN 열은 검증 구간 라벨로 배운 값이라 쓰지 않는다
        laundering = labels.laundering_keys()
        y = labels.attach(m.keys, laundering)
    spans = tune.event_spans(laundering)
    candidates = tune.boundaries(spans)
    b = tune.pick_boundary(candidates)
    day = m.keys["day"].to_numpy(zero_copy_only=False)
    fit, valid = ~m.is_eval & (day < b.day), ~m.is_eval & (day >= b.day)
    budget = labels.count_between(laundering, b.day, EVAL_START.date()) * MAIN_BUDGET
    rows = [(c.day, c.fit_events, c.valid_events, c.straddling) for c in candidates]
    title = f"검증 시작 후보(규칙: 검증 사건 {tune.MIN_VALID_EVENTS}개 이상인 가장 늦은 날)"
    cols = ("날짜", "학습 사건", "검증 사건", "걸침")
    console.print(_marked(title, cols, rows, candidates.index(b)))
    info = {
        "행(학습 / 검증)": f"{fit.sum():,} / {valid.sum():,}",
        "라벨 1(학습 / 검증)": f"{int(y[fit].sum()):,} / {int(y[valid].sum()):,}",
        "검증 예산(세탁 거래 × 2)": budget, "격자": len(tune.GRID), "특징 열": len(m.columns),
        "끝난 설정(체크포인트)": len(tune.load_trials()),
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if check_only:
        return console.print("[green]OK[/]")
    ids, keys_v = tune.valid_event_ids(spans, b.day), m.keys.filter(pa.array(valid))
    trials = _tune_trials(
        m, y, fit, valid, lambda s: tune.hits(s, keys_v, laundering, ids, budget), sample, resume
    )
    _tune_finish(trials, len(ids), sample, time.time() - t0)


def _tune_finish(trials: list[dict], n_events: int, sample: bool, seconds: float) -> None:
    chosen = tune.best(trials)
    trials = sorted(trials, key=lambda x: (-x["hit"], -x["aucpr"]))
    rows = [(tr["name"], tr["hit"], f"{tr['aucpr']:.4f}", tr["trees"]) for tr in trials]
    title = f"검증 결과 ({seconds:,.1f}s{', 표본' if sample else ''})"
    cols = ("설정", f"적중/{n_events}", "aucpr", "나무 수")
    console.print(_marked(title, cols, rows, trials.index(chosen)))
    total = len(tune.GRID) + 1
    if sample:
        est = seconds * 10 * total / len(trials) / 60
        return console.print(f"전체 예상 약 {est:,.0f}분. 본 실행: make detect-tune")
    if chosen["name"] == tune.BASELINE:
        console.print("지금 설정보다 검증 적중이 많은 후보가 없다 → 설정 유지(params.json 안 씀)")
    else:
        tune.save_params(chosen)
        console.print(f"{tune.PARAMS_PATH} ← {tune.load_params()}")
        console.print(
            '다음: make detect-xgb G="--gnn --tuned" → make eval-hit A=--model=xgb_gnn_tuned'
        )
    ok = len(trials) == total
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    raise typer.Exit(0 if ok else 1)


@app.command("tiers")
def tiers_cmd(model: ModelName = DEFAULT_MODEL, fit: Fit = False) -> None:
    """점수 → green/yellow/red. --fit은 보정 기간에서 경계값만 출력, 본 실행은 BOUNDS로 채운다."""
    t0 = time.time()
    with console.status("경보·라벨 읽는 중"):
        alerts = _alerts_of(model)
        laundering = labels.laundering_keys()
    second = tiers.SECOND.get(model)
    judge = tiers.judged(alerts, _alerts_of(second)) if second else alerts
    budget = labels.count_between(laundering, EVAL_START.date(), CHECK_START.date())
    bounds = tiers.fit(alerts, laundering, budget, judge) if fit else tiers.BOUNDS.get(model)
    if bounds is None:
        raise SystemExit(
            f"BOUNDS에 '{model}'이 없다. `aml-detect tiers --fit --model {model}` 뒤 적는다"
        )
    n_calib = tiers.events_between(laundering, EVAL_START.date(), CHECK_START.date())
    n_check = len(tiers.check_events(laundering))
    info = {
        "모델": model, "🟢 판단": f"{model}·{second} 중 높은 점수" if second else "자기 점수",
        "경보(보정 / 확인)": _calib_check(alerts),
        "세탁 사건(보정 기간 / 확인: 그 뒤에 시작)": f"{n_calib:,} / {n_check:,}",
        "보정 기간 예산(라벨 1 거래 × 1)": budget,
        "GREEN / RED": f"{bounds[0]:.4f} / {bounds[1]:.4f}{' (BOUNDS에 적을 값)' if fit else ''}",
    }  # fmt: skip
    console.print(_table("경계" if fit else "경계(코드 상수)", info))
    tiered = alerts.set_column(
        alerts.schema.get_field_index("tier"),
        "tier",
        tiers.assign(alerts["score"].to_numpy(), bounds, judge["score"].to_numpy()),
    )
    counts = tiers.summary(tiered)
    missed = tiers.missed_events(tiered, laundering)
    tails = tiers.green_tails(tiered, laundering)
    n = tiered.num_rows
    rows = {f"🟢 green ({counts['green'] / n:.1%})": counts["green"],
            f"🟡 yellow ({counts['yellow'] / n:.1%})": counts["yellow"],
            f"🔴 red ({counts['red'] / n:.1%})": counts["red"],
            "green 중 재검토 표본(5%)": counts["review"],
            "확인 사건 중 전부 green인 사건": f"{len(missed)}개 {missed[:10] or ''}",
            "참고: 보정 사건 중 꼬리만 green": f"{len(tails)}개"}  # fmt: skip
    if fit:
        rows["참고: 놓침 1 / 2건 허용 시 GREEN(🟢 비율)"] = " / ".join(
            f"{g:.3f} ({s:.0%})"
            for g, s in (tiers.green_if_missing(judge, laundering, k) for k in (1, 2))
        )
        rows.update(_counted_margin_rows(judge, laundering))
    elif missed:
        rows["aml.alerts (green → yellow)"] = xgb.publish(tiers.without_green(tiered), model)
    else:
        rows["aml.alerts"] = xgb.publish(tiered, model)
    console.print(_table(f"구간 ({time.time() - t0:,.1f}s{', 미리 보기' if fit else ''})", rows))
    enough = min(n_calib, n_check) >= tiers.MIN_EVENTS
    if not enough:
        console.print(
            f"[red]미달: 보정·확인 사건 {tiers.MIN_EVENTS}개 미만. CHECK_START를 다시 본다[/]"
        )
    else:
        console.print(
            "[green]통과[/]" if not missed else "[red]미달: 🟢를 켤 수 없다. green은 yellow로[/]"
        )
    raise typer.Exit(0 if enough and not missed else 1)


def _counted_margin_rows(judge, laundering) -> dict:
    """미리 보기(ADR 0024): 보정 기간 바닥 사건과, 여유를 센 값으로 바꾸면 GREEN·🟢가 얼마인지."""
    bottom = tiers.floor(judge, laundering)
    margin = tiers.counted_margin(judge, laundering)
    green = bottom[0][1] * (1 - margin)
    share = float(pc.mean(pc.less(judge["score"], green)).as_py() or 0.0)
    tiered = judge.set_column(
        judge.schema.get_field_index("tier"),
        "tier",
        tiers.assign(judge["score"].to_numpy(), (green, 2.0)),
    )
    missed = tiers.missed_events(tiered, laundering)
    return {
        "보정 기간 바닥 사건 3개(번호 점수)": ", ".join(f"{i} {v:.4f}" for i, v in bottom),
        "지금 여유 / 센 여유(1 - 최저/둘째, ADR 0024)": f"{tiers.MARGIN:.3f} / {margin:.3f}",
        "센 여유로 GREEN(🟢 비율) / 확인 사건 놓침": f"{green:.4f} ({share:.1%}) / {len(missed)}개",
    }


def _alerts_of(model: str):
    a = lake.read("aml", "alerts")
    a = a.filter(pc.equal(a["model"], model))
    if a.num_rows == 0:
        raise SystemExit(f"aml.alerts에 model = '{model}' 행이 없다. make detect-xgb 먼저")
    return a


def _calib_check(alerts) -> str:
    calib = tiers.between(alerts, EVAL_START.date(), CHECK_START.date()).num_rows
    return f"{calib:,} / {alerts.num_rows - calib:,}"


@app.command("garg")
def garg_cmd(check_only: Check = False, sample: Sample = False, resume: Resume = False) -> None:
    """거래 쌍 → 무방향 그래프(허브 1% 제거) → 계좌별 GARG 17열 → Neo4j. stream + graph 프로필."""
    t0 = time.time()
    with console.status("거래 쌍·라벨 읽는 중"):
        p = garg.pairs()
        g, hubs = garg.build_graph(p)
        touched, gone = garg.hub_impact(hubs, labels.laundering_keys())
    done = garg.done_nodes() if resume else set()
    todo = [n for n in g.nodes if n not in done]
    info = {
        "거래 쌍(고유, 자기 제외)": p.num_rows,
        "계좌 / 간선(허브 제거 뒤)": f"{g.number_of_nodes():,} / {g.number_of_edges():,}",
        f"제거된 허브(차수 상위 {garg.HUB_QUANTILE:.0%})": len(hubs),
        "허브에 닿는 세탁 사건 / 전부 허브인 사건": f"{touched:,} / {gone:,}",
        "체크포인트에 있는 계좌 / 남은 계좌": f"{len(done):,} / {len(todo):,}",
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if check_only:
        store.connect().close()
        return console.print("[green]OK[/]")
    if sample:
        todo = todo[: SAMPLE_ROWS // 10]
    with Progress(console=console) as bar:
        task = bar.add_task("블록 밀도", total=len(todo))
        measured = garg.measure(g, todo, save=not sample, progress=lambda n: bar.advance(task, n))
    secs = time.time() - t0
    if sample:
        est = secs / max(len(todo), 1) * g.number_of_nodes()
        console.print(
            _table(f"표본 ({secs:,.1f}s)", {"계좌": len(todo), "전체 예상": f"{est / 60:,.1f}분"})
        )
        return console.print("[green]통과[/]")
    feats = garg.features(g, garg.all_measures() if resume else measured, hubs)
    driver = store.connect()
    n = garg.write(driver, feats)
    driver.close()
    top = feats.sort_values("garg_score", ascending=False).head(3)
    rows = {
        "쓴 계좌 = 그래프 계좌 + 허브": f"{n:,} = {g.number_of_nodes():,} + {len(hubs):,}",
        "점수 범위": f"{feats['garg_score'].min():.3f} ~ {feats['garg_score'].max():.3f}",
        "점수 1.0인 계좌": int((feats["garg_score"] >= 0.999).sum()),
        "상위 3": ", ".join(f"{i} ({r.garg_score:.2f}, 거래처 {int(r.garg_degree)})"
                          for i, r in top.iterrows()),
    }  # fmt: skip
    console.print(_table(f"끝 검증 ({time.time() - t0:,.1f}s)", rows))
    ok = (
        n == g.number_of_nodes() + len(hubs)
        and -1 <= feats["garg_score"].min() <= feats["garg_score"].max() <= 1
    )
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    if ok:
        console.print("다음: make detect-xgb G=--garg")
    raise typer.Exit(0 if ok else 1)


@app.command("gnn")
def gnn_cmd(check_only: Check = False, sample: Sample = False, resume: Resume = False) -> None:
    """거래 쌍 + 계좌 특징 → GraphSAGE(학습 기간 라벨) → 계좌별 gnn_* 33열 → Neo4j. stream+graph."""
    from aml_kg.detect import gnn  # torch는 여기서만 든다

    t0 = time.time()
    with console.status("거래 쌍·특징·라벨 읽는 중"):
        driver = store.connect()
        g = gnn.build(garg.pairs(), gnn.node_features(driver), labels.laundering_keys())
    seeds = range(data.GNN_SEEDS)
    saved = [gnn.checkpoint(s) if resume else None for s in seeds]
    done = [s["epoch"] if s else 0 for s in saved]
    info = {
        "계좌 / 간선(양방향)": f"{len(g.ids):,} / {g.edge_index.shape[1] // 2:,}",
        "특징 열(계좌 합 10 + 일수 + GDS 2)": g.x.shape[1],
        "라벨 1 계좌(학습 기간) / 손실에서 뺀 계좌(평가 기간 세탁)":
            f"{int(g.y.sum()):,} / {int((~g.train_mask).sum()):,}",
        "장치": str(gnn.device()), "학습할 GNN 수(seed 0부터, ADR 0031)": len(seeds),
        "체크포인트 에폭(seed별) / 고정 에폭": f"{done} / {gnn.EPOCHS}",
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if check_only:
        driver.close()
        return console.print("[green]OK[/]")
    if sample:
        driver.close()
        return _gnn_sample(gnn, g, t0)
    outs, written = [], []
    with Progress(console=console) as bar:
        task = bar.add_task("에폭", total=gnn.EPOCHS * len(seeds), completed=sum(done))
        for seed in seeds:

            def tick(epoch: int, loss: float, seed: int = seed) -> None:
                text = f"seed {seed} 에폭 {epoch + 1} (손실 {loss:.3f})"
                bar.update(task, advance=1, description=text)

            model, _ = gnn.fit(g, resume, tick, seed)
            outs.append(gnn.embed(model, g))
            written.append(gnn.write(driver, g, outs[-1], data.gnn_columns(seed)))
    driver.close()
    _gnn_finish(g, outs, written, t0)


def _gnn_sample(gnn, g, t0: float) -> None:
    sub = gnn.subgraph(g, SAMPLE_ROWS // 10)
    t1 = time.time()
    gnn.train(sub, epochs=1)
    secs = time.time() - t1
    est = secs * len(g.ids) / len(sub.ids) * gnn.EPOCHS * data.GNN_SEEDS / 60
    rows = {"표본 계좌 / 간선": f"{len(sub.ids):,} / {sub.edge_index.shape[1] // 2:,}",
            "1에폭": f"{secs:,.1f}s",
            f"{gnn.EPOCHS}에폭 × GNN {data.GNN_SEEDS}개 예상": f"{est:,.1f}분"}  # fmt: skip
    console.print(_table(f"표본 ({time.time() - t0:,.1f}s)", rows))
    console.print("[green]통과[/]")


def _gnn_finish(g, outs: list, written: list[int], t0: float) -> None:
    from aml_kg.detect import gnn

    y = g.y.numpy()
    scores = [out[:, -1] for out in outs]
    rows = {
        "쓴 계좌(seed별) = 그래프 계좌": f"{written} = {len(g.ids):,}",
        "학습 에폭(고정, ADR 0023) × GNN 수(ADR 0031)": f"{gnn.EPOCHS} × {len(outs)}",
    }
    for seed, score in enumerate(scores):
        rows[f"seed {seed}: 평균 점수(학습 라벨 1 / 0) · 0.5 이상 계좌"] = (
            f"{_means(score, y)} · {(score >= 0.5).sum():,}"
        )
    console.print(_table(f"끝 검증 ({time.time() - t0:,.1f}s)", rows))
    ok = len(outs) == data.GNN_SEEDS and all(
        n == len(g.ids)
        and 0 <= score.min() <= score.max() <= 1
        and score[y == 1].mean() > score[y == 0].mean()
        for n, score in zip(written, scores, strict=True)
    )
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    if ok:
        console.print("다음: make detect-xgb G=--gnn")
    raise typer.Exit(0 if ok else 1)


@app.command("gnn-stop")
def gnn_stop_cmd(check_only: Check = False, sample: Sample = False, resume: Resume = False) -> None:
    """GNN을 멈출 에폭을 학습 기간 안의 검증 계좌로 센다(ADR 0023). data/gnn/stop*.json만 쓴다."""
    from aml_kg.detect import gnn, stop  # torch는 여기서만 든다

    t0 = time.time()
    with console.status("거래 쌍·특징·라벨 읽는 중"):
        driver = store.connect()
        laundering = labels.laundering_keys()
        g = gnn.build(garg.pairs(), gnn.node_features(driver), laundering)
        driver.close()
    b = tune.pick_boundary(tune.boundaries(tune.event_spans(laundering)))
    valid = stop.holdout(g, stop.valid_positives(laundering, b.day))
    fit, y = g.train_mask & ~valid, g.y == 1
    info = {
        "검증 시작(ADR 0021과 같은 규칙)": str(b.day),
        "세탁 계좌(학습 / 검증)": f"{int((y & fit).sum()):,} / {int((y & valid).sum()):,}",
        "라벨 0 계좌(학습 / 검증)": f"{int((~y & fit).sum()):,} / {int((~y & valid).sum()):,}",
        "손실에서 뺀 계좌(평가 기간 세탁)": int((~g.train_mask).sum()),
        "seed / 에폭": f"{len(stop.SEEDS)} / {stop.MAX_EPOCHS}",
        "끝난 seed(체크포인트)": len(stop.load()),
    }
    console.print(_table("사전 점검", info))
    if check_only:
        return console.print("[green]OK[/]")
    seeds, epochs = (stop.SEEDS[:1], 5) if sample else (stop.SEEDS, stop.MAX_EPOCHS)
    curves = _stop_curves(stop, g, valid, (seeds, epochs), sample, resume)
    seconds = time.time() - t0
    _stop_curve_table(stop, curves, f"{seconds:,.1f}s{', 표본' if sample else ''}")
    if sample:
        est = seconds * stop.MAX_EPOCHS / epochs * len(stop.SEEDS) / 60
        return console.print(
            f"[green]통과[/] 전체 예상 약 {est:,.0f}분(최대). 본 실행: make gnn-stop"
        )
    _stop_finish(stop, curves, epochs)


def _stop_curves(stop, g, valid, plan: tuple, sample: bool, resume: bool) -> list[dict]:
    """seed마다 곡선을 재고 한 줄씩 체크포인트. plan = (seed들, 에폭 수)."""
    seeds, epochs = plan
    path = stop.CURVES.with_suffix(".sample.jsonl") if sample else stop.CURVES
    if not resume and path.exists():
        path.unlink()
    done = {c["seed"] for c in stop.load(path)}
    with Progress(console=console) as bar:
        task = bar.add_task("에폭", total=len(seeds) * epochs, completed=len(done) * epochs)
        for seed in (s for s in seeds if s not in done):

            def tick(epoch: int, ap: float, seed: int = seed) -> None:
                text = f"seed {seed} 에폭 {epoch + 1} (검증 AP {ap:.3f})"
                bar.update(task, advance=1, description=text)

            stop.save(stop.curve(g, valid, seed, epochs, tick), path)
    return stop.load(path)


def _stop_curve_table(stop, curves: list[dict], note: str) -> None:
    """에폭 10등분 지점과 고른 에폭의 검증 AP(seed 평균·범위)."""
    epochs, chosen = len(curves[0]["ap"]), stop.pick(curves)
    step = max(epochs // 10, 1)
    shown = sorted({*range(step, epochs + 1, step), chosen})
    rows = []
    for e in shown:
        ap = [c["ap"][e - 1] for c in curves]
        rows.append((e, f"{sum(ap) / len(ap):.4f}", f"{min(ap):.4f} ~ {max(ap):.4f}"))
    cols = ("에폭", "평균", "seed 범위")
    console.print(_marked(f"에폭별 검증 AP ({note})", cols, rows, shown.index(chosen)))


def _stop_finish(stop, curves: list[dict], epochs: int) -> None:
    s = stop.summary(curves)
    result = {
        "검증으로 고른 에폭": s["epochs"],
        "그때 검증 AP(평균)": s["ap"],
        "그때 seed 범위": "{:.4f} ~ {:.4f}".format(*s["ap_range"]),
        "seed별 가장 좋은 에폭": ", ".join(map(str, s["best_epochs"])),
        "옛 규칙(학습 손실·5번)이 고르는 에폭": ", ".join(map(str, s["now_epochs"])),
        "옛 규칙의 검증 AP(평균)": s["now_ap"],
        "옛 규칙 seed 범위": "{:.4f} ~ {:.4f}".format(*s["now_ap_range"]),
    }
    console.print(_table("고르기", result))
    stop.CHOSEN.write_text(json.dumps(s))
    if s["keep"]:
        console.print("옛 규칙(학습 손실)의 검증 AP가 같거나 높다(ADR 0023 5항)")
    else:
        cap = "(상한. 더 늘리지 않는다, ADR 0023 덧붙임) " if s["at_cap"] else ""
        console.print(f"{s['epochs']}에폭 고정이 후보 {cap}→ 평가 기간 채점(ADR 0023 6항)")
    ok = len(curves) == len(stop.SEEDS) and all(len(c["ap"]) == epochs for c in curves)
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    raise typer.Exit(0 if ok else 1)


@app.command("gnn-stop-eval")
def gnn_stop_eval_cmd(
    check_only: Check = False, sample: Sample = False, resume: Resume = False
) -> None:
    """고른 에폭 고정으로 GNN을 다시 학습해 평가 기간에서 채점한다(ADR 0023 6항)."""
    from aml_kg.detect import gnn, stop, stop_eval  # torch는 여기서만 든다

    t0 = time.time()
    epochs = stop_eval.chosen()
    with console.status("거래 쌍·특징·라벨·경보 읽는 중"):
        driver = store.connect()
        laundering = labels.laundering_keys()
        g = gnn.build(garg.pairs(), gnn.node_features(driver), laundering)
        driver.close()
        m = data.load(with_graph=True)
        y = labels.attach(m.keys, laundering)
        budget = labels.count_between(laundering, EVAL_START.date(), CHECK_START.date())
        second = _alerts_of(tiers.SECOND[DEFAULT_MODEL])
        exam = stop_eval.Exam(second, laundering, labels.eval_split(), budget)
        now = stop_eval.score(_alerts_of(DEFAULT_MODEL), exam)
    info = {
        "검증으로 고른 에폭(stop.json)": epochs,
        "행(학습 / 평가)": f"{(~m.is_eval).sum():,} / {m.is_eval.sum():,}",
        f"지금 {DEFAULT_MODEL}: 적중 / 🟢": _hit_green(now),
        "기록(ADR 0022): 적중 / 🟢": _hit_green({**now, **stop_eval.NOW}),
        "seed": len(stop.SEEDS), "끝난 seed(체크포인트)": len(stop.load(stop_eval.ROWS)),
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if not stop_eval.matches_record(now):
        console.print("[red]미달: 지금 모델의 채점이 기록과 다르다. 경보 표를 확인[/]")
        raise typer.Exit(1)
    if check_only:
        return console.print("[green]OK[/]")
    plan = (stop.SEEDS[:1], 5, 10) if sample else (stop.SEEDS, epochs, 1)
    rows = _stop_eval_rows(stop_eval, (g, m, y, exam), plan, resume and not sample)
    seconds = time.time() - t0
    _stop_eval_table(now, rows, f"{seconds:,.1f}s{', 표본' if sample else ''}")
    if sample:
        est = seconds * epochs / 5 * len(stop.SEEDS) / 60
        return console.print(
            f"[green]통과[/] 전체 예상 약 {est:,.0f}분(최대). 본 실행: make gnn-stop-eval"
        )
    _stop_eval_finish(stop_eval, now, rows, len(stop.SEEDS))


def _hit_green(r: dict) -> str:
    return f"{r['hit']}/{r['events']} / {r['green']:.1%}"


def _stop_eval_rows(stop_eval, inputs: tuple, plan: tuple, resume: bool) -> list[dict]:
    """seed마다 학습 → XGBoost → 채점, 한 줄씩 체크포인트. plan = (seed들, 에폭, 학습 행 간격)."""
    from aml_kg.detect import stop

    (g, m, y, exam), (seeds, epochs, step) = inputs, plan
    save = step == 1  # 표본은 아무것도 쓰지 않는다
    if save and not resume and stop_eval.ROWS.exists():
        stop_eval.ROWS.unlink()
    rows = stop.load(stop_eval.ROWS) if save else []
    done = {r["seed"] for r in rows}
    with Progress(console=console) as bar:
        task = bar.add_task("에폭", total=len(seeds) * epochs, completed=len(done) * epochs)
        for seed in (s for s in seeds if s not in done):

            def tick(epoch: int, loss: float, seed: int = seed) -> None:
                text = f"seed {seed} 에폭 {epoch + 1} (손실 {loss:.3f})"
                bar.update(task, advance=1, description=text)

            model, out = stop_eval.embed_fixed(g, seed, epochs, tick)
            bar.update(task, description=f"seed {seed} XGBoost·채점")
            alerts = stop_eval.alerts_for(stop_eval.attach(m, g.ids, out), y, step)
            row = {"seed": seed, "epochs": epochs, **stop_eval.score(alerts, exam)}
            if save and seed == stop_eval.CANDIDATE_SEED:
                row["published"] = stop_eval.keep_candidate(model, alerts)
            if save:
                stop.save(row, stop_eval.ROWS)
            rows.append(row)
    return rows


def _stop_eval_table(now: dict, rows: list[dict], note: str) -> None:
    t = Table(title=f"평가 기간 채점 ({note})")
    for col in ("", f"적중/{now['events']}", "🟢", "GREEN", "확인 기간 놓침"):
        t.add_column(col, justify="right")
    named = [("지금 " + DEFAULT_MODEL, now)] + [
        (f"seed {r['seed']}{' (후보)' if r['seed'] == 0 else ''}", r) for r in rows
    ]
    for name, r in named:
        t.add_row(name, str(r["hit"]), f"{r['green']:.1%}", f"{r['green_bound']:.4f}",
                  str(r["missed"]))  # fmt: skip
    console.print(t)


def _stop_eval_finish(stop_eval, now: dict, rows: list[dict], n_seeds: int) -> None:
    cand = next(r for r in rows if r["seed"] == stop_eval.CANDIDATE_SEED)
    hits, greens = [r["hit"] for r in rows], [r["green"] for r in rows]
    spread = f"적중 {min(hits)}~{max(hits)}, 🟢 {min(greens):.1%}~{max(greens):.1%}"
    console.print(f"seed {n_seeds}개 범위: {spread}")
    if not stop_eval.adopt(now, cand):
        console.print("후보가 채택 조건(둘 다 지금 이상, 하나는 더 큼) 미달 → 지금 가중치 유지")
    elif abs(cand["hit"] - now["hit"]) <= stop_eval.SAME_HITS:
        console.print("후보가 채택 조건 통과(적중 차이 3건 안쪽 → '재현되는 가중치로 바꿨다')")
    else:
        console.print("후보가 채택 조건 통과")
    ok = len(rows) == n_seeds
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    raise typer.Exit(0 if ok else 1)


SAMPLE_ACCOUNTS = 10_000
EDGES_SINCE = "MATCH ()-[s:SENT]->() WHERE s.ts >= localdatetime($start) RETURN count(s) AS n"
MAX_OUT = """MATCH (a:Account)-[s:SENT]->() WHERE s.ts >= localdatetime($start)
WITH a, count(s) AS d RETURN max(d) AS n"""


@app.command("rules")
def rules_cmd(check_only: Check = False, sample: Sample = False, resume: Resume = False) -> None:
    """규칙 4개를 Neo4j에서 돌려 (계좌, 날짜)마다 걸린 규칙·거래를 aml.alerts에 쓴다."""
    t0 = time.time()
    driver = store.connect()
    start = EVAL_START.isoformat()
    n = driver.execute_query(EDGES_SINCE, start=start)[0][0]["n"]
    hub = driver.execute_query(MAX_OUT, start=start)[0][0]["n"]
    hubs = rules.hubs(driver)
    touched, gone = garg.hub_impact(set(hubs), labels.laundering_keys())
    info = {
        "평가 기간 간선(SENT)": n,
        "최대 출차수": hub,
        f"CYCLE 제외 허브(출차수 > {rules.HUB_OUT:,})": len(hubs),
        "허브에 닿은 세탁 사건 / 전부 허브인 사건": f"{touched} / {gone}",
        "규칙": ", ".join(rules.RULES),
    }
    console.print(_table("사전 점검", info))
    if check_only:
        driver.close()
        return console.print("[green]OK[/]" if n else "[red]평가 기간 간선이 없다[/]")
    hits, rows = [], {}
    for name in rules.RULES:
        if name == "CYCLE" and not sample:
            found, sec = _cycle_chunks(driver, hubs, resume)
        else:
            with console.status(f"{name} 실행 중"):
                found, sec = rules.run_rule(driver, name, SAMPLE_ACCOUNTS if sample else 0, hubs)
        hits += found
        rows[name] = f"{len(found):,}건 ({sec:,.1f}s)"
    driver.close()
    if sample:
        console.print(_table("표본 · 계좌 1만 개", rows))
        msg = "[green]통과[/]" if hits else "[yellow]표본에서 적중 0, 전체로 확인[/]"
        return console.print(msg)
    out = rules.alerts(hits, xgb.tx_snapshot_id())
    rows["(계좌, 날짜) 경보"] = out.num_rows
    rows["aml.alerts"] = xgb.publish(out, rules.MODEL)
    rules.CHECKPOINT.unlink(missing_ok=True)
    console.print(_table(f"끝 검증 ({time.time() - t0:,.1f}s)", rows))
    console.print(f"채점: make eval-hit A=--model={rules.MODEL}")


def _cycle_chunks(driver, hubs: list[str], resume: bool) -> tuple[list[rules.Hit], float]:
    """CYCLE을 계좌 1만 개 구간으로, 진행바와 체크포인트(data/rules/). 끊기면 --resume."""
    total = len(rules.offsets(rules.account_count(driver)))
    done = len(rules.load_checkpoint()[0]) if resume else 0
    with Progress(console=console) as bar:
        task = bar.add_task("CYCLE (구간 1만 계좌)", total=total, completed=done)
        return rules.run_cycle(driver, hubs, resume, lambda: bar.advance(task))
