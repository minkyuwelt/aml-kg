"""그래프 적재기 CLI. 예: uv run aml-graph entities --limit 10000 (make graph-sample)

entities --check   창고·Neo4j 접속, 네 표의 행 수, 디스크 여유만 보인다(쓰지 않음).
entities --limit N 주체 N개만 끝까지(검사 → MERGE → 끝 검증). 표본 1만으로 전체 시간을 어림한다.
entities --resume  data/graph-entities.state의 다음 묶음부터.
"""

import os
import shutil
import time
from typing import Annotated

import typer
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from aml_kg import lake
from aml_kg.graph import entities, store
from aml_kg.graph.batches import TABLES
from aml_kg.kyc.schema import NAMESPACE
from aml_kg.settings import settings

app = typer.Typer(add_completion=False)
console = Console()


def _table(title: str, rows: dict) -> Table:
    t = Table(title=title)
    t.add_column("항목")
    t.add_column("값", justify="right")
    for k, v in rows.items():
        t.add_row(str(k), f"{v:,}" if isinstance(v, int) else str(v))
    return t


def check() -> None:
    cat = lake.catalog()
    rows = {}
    for name in TABLES:
        col = cat.load_table((NAMESPACE, name)).schema().column_names[0]
        rows[f"aml.{name}"] = lake.read(NAMESPACE, name, (col,)).num_rows
    driver = store.connect()
    rows["neo4j"] = f"{settings.neo4j_uri} 접속 OK"
    rows.update({f"neo4j {k}": v for k, v in store.counts(driver).items()})
    driver.close()
    rows["disk free (data/)"] = f"{shutil.disk_usage('data').free / 2**30:.1f} GB"
    console.print(_table("사전 점검", rows))
    console.print("[green]OK[/]")


def run(limit: int, resume: bool, workers: int) -> None:
    t0 = time.time()
    with console.status("창고에서 네 표 읽고 묶음 나누는 중"):
        batches = entities.plan(limit)
    n_accounts = sum(len(b.accounts) for b in batches)
    console.print(f"주체 묶음 {len(batches):,}개, 계좌 {n_accounts:,}, 워커 {workers}")
    with Progress(console=console) as progress:
        task = progress.add_task("검사·적재", total=len(batches))
        result = entities.run(batches, resume, workers, lambda b, n: progress.advance(task))
    took = time.time() - t0
    location = entities.publish_errors()
    console.print(f"aml.graph_errors {result.errors:>9,}  {location}")
    _verify(batches, took)


def _verify(batches, took: float) -> None:
    driver = store.connect()
    got, want = store.counts(driver), entities.expected(batches, entities.all_errors())
    driver.close()
    t = Table(title=f"끝 검증 ({took:,.1f}s)")
    for c in ("라벨/관계", "Neo4j", "기대(입력−위반)", ""):
        t.add_column(c, justify="right")
    ok = True
    for k, w in want.items():
        g = got.get(k, 0)
        ok &= g == w
        t.add_row(k, f"{g:,}", f"{w:,}", "OK" if g == w else "다름")
    console.print(t)
    console.print(
        "[green]통과[/]" if ok else "[red]미달[/]: 위반 표(aml.graph_errors)와 로그를 본다"
    )
    raise typer.Exit(0 if ok else 1)


@app.callback()
def main() -> None:
    """창고 → SHACL 검사 → Neo4j 적재."""


@app.command("entities")
def entities_cmd(
    limit: Annotated[int, typer.Option(help="주체 수. 0이면 전체")] = 0,
    check_only: Annotated[bool, typer.Option("--check", help="접속·행 수만 확인")] = False,
    resume: Annotated[bool, typer.Option("--resume", help="마지막 성공 묶음 다음부터")] = False,
    workers: Annotated[int, typer.Option(help="SHACL 검사 프로세스 수")] = os.cpu_count() or 2,
) -> None:
    """은행·계좌·고객·특수주체·대표자를 적재한다. 거래(SENT)는 다음 명령."""
    check() if check_only else run(limit, resume, workers)
