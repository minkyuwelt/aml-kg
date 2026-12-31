"""에이전트 CLI. 예: uv run aml-agent check --account 1:A --date 2022-09-10

check   경보 하나에 도구 4개(경보 → 규칙 패턴 → 이웃 → 제재)를 차례로 불러 근거 꾸러미를 표로.
draft   순서도 전체: 꾸러미 → LLM 초안 → 인용 검사 → 저장 → 사람 승인·반려 (llama-server 필요).
cypher  읽기 전용 Cypher 한 줄.
metrics 3중 지표(ADR 0009): 꾸러미 → 초안 1회(검사 없이) → 인용 유효율·증거 지지율, -c면 반사실도.
metrics-batch  같은 지표를 🔴·🟡 경보 20건에(--check → --limit 2 → 본 실행, 끊기면 --resume).
"""

import time
from collections.abc import Callable
from datetime import date
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.agent import batch, graph, llm, metrics, tools
from aml_kg.agent.facts import Fact, Pack
from aml_kg.eval.split import DEFAULT_MODEL
from aml_kg.graph import store

app = typer.Typer(add_completion=False)
console = Console()

Account = Annotated[str, typer.Option("--account", help="계좌 id(은행:번호)")]
Day = Annotated[str, typer.Option("--date", help="경보 날짜 YYYY-MM-DD")]
Model = Annotated[str, typer.Option("--model", help="aml.alerts의 model")]


def _show(pack: Pack, title: str) -> None:
    t = Table(title=title, show_lines=False)
    t.add_column("id"), t.add_column("종류"), t.add_column("내용", overflow="fold")
    for f in pack.facts:
        t.add_row(f.id, f.type, f.text)
    console.print(t)


@app.command("check")
def check_cmd(account: Account, date_: Day, model: Model = DEFAULT_MODEL) -> None:
    """도구 4개를 차례로 불러 근거 꾸러미를 만든다(쓰지 않음). stream + graph."""
    t0 = time.time()
    day = date.fromisoformat(date_)
    driver = store.connect()
    pack = Pack(tools.get_alert(account, day, model))
    pack.add(tools.match_patterns(account, day))
    pack.add(tools.get_neighbors(driver, account))
    pack.add(tools.check_sanctions(driver, account))
    driver.close()
    _show(pack, f"근거 꾸러미 {account} {day} ({time.time() - t0:.1f}s)")
    kinds = {f.type for f in pack.facts}
    console.print(f"사실 {len(pack.facts)}개, 종류 {sorted(kinds)}")
    console.print(
        "[green]OK[/]" if {"alert", "features"} <= kinds else "[red]경보 또는 특징 행이 없다[/]"
    )


def _gather(driver) -> Callable[[str, date], list[Fact]]:
    def run(account: str, day: date) -> list[Fact]:
        facts = tools.get_alert(account, day) + tools.match_patterns(account, day)
        facts += tools.get_neighbors(driver, account)
        return facts + tools.check_sanctions(driver, account)

    return run


@app.command("draft")
def draft_cmd(
    account: Account,
    date_: Day,
    decision: Annotated[str, typer.Option("--decision", help="approve|reject. 비면 물어본다")] = "",
) -> None:
    """순서도를 끝까지. 초안을 보여 주고 승인(approved)·반려(rejected)를 str_drafts에 적는다."""
    day = date.fromisoformat(date_)
    driver = store.connect()
    deps = graph.Deps(
        _gather(driver),
        llm.local_drafter(),
        tools.save_str_draft,
        tools.decide_str_draft,
        llm.prompt,
    )
    g = graph.build(deps)
    t0 = time.time()
    state = graph.start(g, account, day)
    if state.get("status") == "failed":
        driver.close()
        console.print("[red]초안 실패[/]")
        console.print(" / ".join(state["problems"]), markup=False)
        raise typer.Exit(1)
    console.print(
        f"[bold]초안 {state['draft_id']}[/] ({time.time() - t0:.1f}s, 시도 {state['tries']}회)"
    )
    console.print(state["body"] + "\n", markup=False)  # [id] 인용이 rich 태그로 먹히지 않게
    ok = decision == "approve" if decision else typer.confirm("이 초안을 승인할까요?")
    final = graph.resume(g, account, day, "approved" if ok else "rejected")
    driver.close()
    console.print(f"str:{final['draft_id']} status={final['status']}")


@app.command("cypher")
def cypher_cmd(
    query: Annotated[str, typer.Argument(help="MATCH로 시작하는 읽기 전용 Cypher")],
) -> None:
    """읽기 전용 Cypher를 실행해 사실 목록으로."""
    driver = store.connect()
    pack = Pack(tools.run_cypher_readonly(driver, query))
    driver.close()
    _show(pack, "cypher")


Counter = Annotated[bool, typer.Option("-c", help="반사실도(근거 수만큼 재생성, 몇 분)")]


@app.command("metrics")
def metrics_cmd(account: Account, date_: Day, counterfactual: Counter = False) -> None:
    """3중 지표. 초안은 검사·저장 없이 1회만 써서 모델 그대로를 잰다(저장본은 검사를 통과한 것)."""
    t0 = time.time()
    driver = store.connect()
    facts = _gather(driver)(account, date.fromisoformat(date_))
    driver.close()
    draft = llm.local_drafter()
    body = draft(llm.prompt(facts))
    console.print(body + "\n", markup=False)
    checks = metrics.evidence_support(body, facts)
    for c in checks:
        if c.missing:
            console.print(
                f"근거에 없는 숫자 {', '.join(c.missing)}: {c.sentence[:50]}", markup=False
            )
    rows = {"인용 유효율": metrics.citation_validity(body, facts)}
    rows["증거 지지율"] = metrics.support_ratio(checks)
    if counterfactual:
        rows["반사실 충실도"] = metrics.counterfactual(
            body, facts, lambda fs: draft(llm.prompt(fs))
        )
    _metrics_table(rows, f"STR 3중 지표 {account} {date_} ({time.time() - t0:.0f}s)")


Check = Annotated[bool, typer.Option("--check", help="입력·연결만 점검하고 끝낸다")]
Limit = Annotated[int, typer.Option("--limit", help="경보 수(짝수). 표본은 2")]
Resume = Annotated[bool, typer.Option("--resume", help="결과 파일에 있는 경보는 건너뛴다")]
LABELS = {"validity": "인용 유효율", "support": "증거 지지율", "counterfactual": "반사실 충실도"}


@app.command("metrics-batch")
def metrics_batch_cmd(
    check: Check = False, limit: Limit = batch.N, resume: Resume = False, cf: Counter = False
) -> None:
    """3중 지표를 🔴·🟡 경보 여러 건에. 경보마다 결과 한 줄을 batch.RESULT_PATH에 붙인다."""
    alerts = lake.read("aml", "alerts", where=f"model = '{DEFAULT_MODEL}'")
    picked = batch.pick(alerts, limit)
    driver = store.connect()
    driver.verify_connectivity()
    drafter = llm.local_drafter()  # llama-server가 없으면 여기서 실패한다
    done = {(r["account"], r["date"]) for r in batch.load()} if resume else set()
    todo = [p for p in picked if p[:2] not in done]
    reds = sum(tier == "red" for *_, tier in picked)
    console.print(
        f"경보 {alerts.num_rows:,}건 중 {len(picked)}건 선택(🔴 {reds} · 🟡 {len(picked) - reds}),"
        f" 남은 것 {len(todo)}건 · Neo4j OK · llama-server OK · 결과 파일 {batch.RESULT_PATH}"
    )
    if check or len(picked) < limit:
        driver.close()
        console.print("[green]점검 OK[/]" if len(picked) == limit else "[red]🔴·🟡 경보 부족[/]")
        raise typer.Exit(0 if len(picked) == limit else 1)
    if not resume and batch.RESULT_PATH.exists():
        batch.RESULT_PATH.unlink()  # 새로 시작: 옛 줄과 섞이지 않게
    gather, t0 = _gather(driver), time.time()
    for i, (account, day, tier) in enumerate(todo, 1):
        facts = gather(account, date.fromisoformat(day))
        row = batch.measure(facts, lambda fs: drafter(llm.prompt(fs)), cf)
        batch.append({"account": account, "date": day, "tier": tier, **row})
        per = (time.time() - t0) / i
        left = per * (len(todo) - i) / 60
        line = f"{i}/{len(todo)} {tier} {account} {day} · 근거 {row['facts']}개"
        console.print(f"{line} · {per:.0f}초/건, 남은 시간 약 {left:.1f}분", markup=False)
    driver.close()
    per = (time.time() - t0) / max(len(todo), 1)
    console.print(f"경보 한 건에 {per:.0f}초 → {batch.N}건이면 약 {per * batch.N / 60:.0f}분")
    _batch_report({p[:2] for p in picked})


def _batch_report(picked: set[tuple[str, str]]) -> None:
    """구간별·전체 표와 끝 검증(결과 줄 수 = 고른 경보 수)."""
    rows = [r for r in batch.load() if (r["account"], r["date"]) in picked]
    for group, ratios in batch.summarize(rows).items():
        n = sum(group in ("전체", r["tier"]) for r in rows)
        named = {LABELS[k]: r for k, r in ratios.items() if r.total}
        _metrics_table(named, f"STR 3중 지표 · {group} · 경보 {n}건")
    ok = len(rows) == len(picked)
    console.print(
        f"끝 검증: 결과 {len(rows)}줄 / 고른 경보 {len(picked)}건 → {'OK' if ok else '불일치'}"
    )
    raise typer.Exit(0 if ok else 1)


def _metrics_table(rows: dict[str, metrics.Ratio], title: str) -> None:
    t = Table(title=title)
    (
        t.add_column("지표"),
        t.add_column("값", justify="right"),
        t.add_column("분자/분모", justify="right"),
    )
    for name, r in rows.items():
        t.add_row(name, "-" if r.rate is None else f"{r.rate:.2f}", f"{r.hit}/{r.total}")
    console.print(t)
