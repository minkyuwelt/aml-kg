"""그래프 적재기 CLI. 예: uv run aml-graph entities --limit 10000 (make graph-sample)

entities      은행·계좌·고객·특수주체·대표자(주체). 먼저 돌린다.
transactions  거래 → (from)-[:SENT]->(to). 주체가 적재된 뒤.
gds           Louvain·PageRank → Account.community·pagerank. 거래 적재 뒤. --sample은 미리 보기.
공통 옵션  --check  창고·Neo4j 접속, 행 수, 디스크 여유만(쓰지 않음)
          --limit N 앞 N건만 끝까지(검사 → MERGE → 끝 검증). 표본으로 전체 시간을 어림한다
          --resume  data/graph-<단계>.state의 다음 묶음부터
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
from aml_kg.graph import entities, gds, loader, store, transactions
from aml_kg.graph.batches import TABLES
from aml_kg.kyc.schema import NAMESPACE
from aml_kg.settings import settings

app = typer.Typer(add_completion=False)
console = Console()
Limit = Annotated[int, typer.Option(help="앞 N건만(주체 수 또는 거래 수). 0이면 전체")]
Check = Annotated[bool, typer.Option("--check", help="접속·행 수만 확인")]
Resume = Annotated[bool, typer.Option("--resume", help="마지막 성공 묶음 다음부터")]
Workers = Annotated[int, typer.Option(help="SHACL 검사 프로세스 수")]
Sample = Annotated[bool, typer.Option("--sample", help="투영 + 계산 결과 상위 5만 보기, 쓰지 않음")]
CPUS = os.cpu_count() or 2


def _fmt(v) -> str:
    return f"{v:,}" if isinstance(v, int) else f"{v:.4f}" if isinstance(v, float) else str(v)


def _table(title: str, rows: dict) -> Table:
    t = Table(title=title)
    t.add_column("항목")
    t.add_column("값", justify="right")
    for k, v in rows.items():
        t.add_row(str(k), _fmt(v))
    return t


def check(tables: tuple[str, ...]) -> None:
    cat = lake.catalog()
    rows = {}
    for name in tables:
        col = cat.load_table((NAMESPACE, name)).schema().column_names[0]
        rows[f"aml.{name}"] = lake.read(NAMESPACE, name, (col,)).num_rows
    driver = store.connect()
    rows["neo4j"] = f"{settings.neo4j_uri} 접속 OK"
    rows.update({f"neo4j {k}": v for k, v in store.counts(driver).items()})
    driver.close()
    rows["disk free (data/)"] = f"{shutil.disk_usage('data').free / 2**30:.1f} GB"
    console.print(_table("사전 점검", rows))
    console.print("[green]OK[/]")


def run(stage, limit: int, resume: bool, workers: int, unit: str) -> None:
    t0 = time.time()
    with console.status("창고에서 읽고 묶음 나누는 중"):
        batches = stage.plan(limit)
    console.print(f"{unit} 묶음 {len(batches):,}개, 워커 {workers}")
    with Progress(console=console) as progress:
        task = progress.add_task("검사·적재", total=len(batches))
        result = loader.run(
            stage.STAGE, batches, resume, workers, lambda b, n: progress.advance(task)
        )
    took = time.time() - t0
    location = loader.publish_errors(stage.STAGE)
    console.print(f"aml.graph_errors({stage.STAGE.name}) {result.errors:>9,}  {location}")
    _verify(stage.expected(batches, loader.errors(stage.STAGE)), took)


def _verify(want: dict[str, int], took: float) -> None:
    driver = store.connect()
    got = store.counts(driver)
    driver.close()
    t = Table(title=f"끝 검증 ({took:,.1f}s)")
    for c in ("라벨/관계", "Neo4j", "기대(입력−위반)", ""):
        t.add_column(c, justify="right")
    ok = True
    for k, w in want.items():
        g = got.get(k, 0)
        ok &= g == w > 0  # 전부 위반으로 빠져 0 = 0이 되는 경우는 통과가 아니다
        t.add_row(k, f"{g:,}", f"{w:,}", "OK" if g == w > 0 else "다름")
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
    limit: Limit = 0, check_only: Check = False, resume: Resume = False,
    workers: Workers = CPUS,
) -> None:  # fmt: skip
    """은행·계좌·고객·특수주체·대표자를 적재한다(주체 5,000개 묶음, 규칙 11개 전부)."""
    check(TABLES) if check_only else run(entities, limit, resume, workers, "주체")


@app.command("transactions")
def transactions_cmd(
    limit: Limit = 0, check_only: Check = False, resume: Resume = False,
    workers: Workers = CPUS,
) -> None:  # fmt: skip
    """거래를 SENT 관계로 적재한다(1만 건 묶음, 거래 규칙 9·11). 주체 적재 뒤에."""
    if check_only:
        return check(("transactions",))
    run(transactions, limit, resume, workers, "거래")


@app.command("gds")
def gds_cmd(check_only: Check = False, sample: Sample = False) -> None:
    """GDS로 Account.community(Louvain)·pagerank(PageRank)를 쓴다. 거래 적재 뒤에. 멱등."""
    driver = store.connect()
    if check_only:
        console.print(_table("사전 점검", gds.check(driver)))
        return console.print("[green]OK[/]")
    t0 = time.time()
    with console.status("투영 만드는 중"):
        g = gds.project(driver)
    console.print(f"투영 {gds.GRAPH}: 계좌 {g['nodeCount']:,}, 계좌 쌍 {g['relationshipCount']:,}")
    if sample:
        for title, rows in gds.sample(driver).items():
            console.print(
                _table(f"{title} (미리 보기, 쓰지 않음)", {r["id"]: r["v"] for r in rows})
            )
        gds.drop(driver)
        return console.print(f"미리 보기 {time.time() - t0:,.1f}s")
    with console.status("Louvain → PageRank 쓰는 중"):
        gds.write(driver)
    gds.drop(driver)
    _gds_verify(gds.summary(driver), time.time() - t0)


def _gds_verify(s: dict, took: float) -> None:
    rows = {
        "대상 계좌(비 system)": s["accounts"],
        "community 있음": s["community"],
        "pagerank 있음": s["pagerank"],
        "커뮤니티 수": s["communities"],
        "가장 큰 커뮤니티": s["biggest"],
    }
    console.print(_table(f"끝 검증 ({took:,.1f}s)", rows))
    ok = gds.passed(s)
    console.print("[green]통과[/]" if ok else "[red]미달[/]: 속성이 빈 계좌가 있다")
    raise typer.Exit(0 if ok else 1)
