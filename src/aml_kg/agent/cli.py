"""에이전트 CLI. 예: uv run aml-agent check --account 1:A --date 2022-09-10

check   경보 하나에 도구 4개(경보 → 규칙 패턴 → 이웃 → 제재)를 차례로 불러 근거 꾸러미를 표로.
draft   순서도 전체: 꾸러미 → LLM 초안 → 인용 검사 → 저장 → 사람 승인·반려 (llama-server 필요).
cypher  읽기 전용 Cypher 한 줄.
metrics 3중 지표(ADR 0009): 꾸러미 → 초안 1회(검사 없이) → 인용 유효율·증거 지지율, -c면 반사실도.
"""

import time
from collections.abc import Callable
from datetime import date
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from aml_kg.agent import graph, llm, metrics, tools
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
