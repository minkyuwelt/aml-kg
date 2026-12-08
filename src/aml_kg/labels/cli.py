"""라벨 적재기 CLI. 예: uv run aml-labels <Trans.csv> <Patterns.txt> (make labels)

--check  Trans 머리글·앞 100행과 Patterns 파일 전체를 읽어 보기만 한다(창고에 쓰지 않음).
본 실행은 Trans 전체를 읽어 eval.tx_labels(전 거래)와 eval.patterns(사건 370개)를 덮어쓴다.
매칭이 애매하면(라벨 0이 사건에 걸림, 한 거래가 두 사건) tx_labels만 pattern_id 없이 쓰고
patterns는 보류한다. 종료 코드 1.
"""

import time
from pathlib import Path
from typing import Annotated

import pyarrow.compute as pc
import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.labels.match import Match, read_trans
from aml_kg.labels.patterns import read_patterns
from aml_kg.labels.schema import NAMESPACE
from aml_kg.replay.reader import read_tx

CHECK_ROWS = 100

app = typer.Typer(add_completion=False)
console = Console()

TransArg = Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="HI-Small_Trans.csv")]
PatternsArg = Annotated[
    Path, typer.Argument(exists=True, dir_okay=False, help="HI-Small_Patterns.txt")
]


def _table(title: str, rows: dict) -> Table:
    table = Table(title=title)
    table.add_column("항목")
    table.add_column("값", justify="right")
    for k, v in rows.items():
        table.add_row(k, f"{v:,}" if isinstance(v, int) else str(v))
    return table


def check(trans: Path, patterns: Path) -> None:
    n = sum(1 for _ in read_tx(trans, limit=CHECK_ROWS))
    pat = read_patterns(patterns)
    by_type = pat.group_by("pattern_type").aggregate([("pattern_id", "count_distinct")])
    by_type = by_type.sort_by([("pattern_id_count_distinct", "descending")])
    rows = dict(
        zip(
            by_type["pattern_type"].to_pylist(),
            by_type["pattern_id_count_distinct"].to_pylist(),
            strict=True,
        )
    )
    rows["합계 사건"] = pc.max(pat["pattern_id"]).as_py() or 0
    rows["사건 거래 줄"] = pat.num_rows
    console.print(_table("Patterns 사건 수", rows))
    console.print(f"[green]OK[/] Trans 머리글 일치, 앞 {n}행 확인")


def load(trans: Path, patterns: Path) -> int:
    t0 = time.time()
    with console.status("Trans CSV 읽는 중"):
        tx = read_trans(trans)
    with console.status("Patterns 매칭 중"):
        m = Match(tx, read_patterns(patterns))
    m.report["읽기·매칭 시간"] = f"{time.time() - t0:,.1f}s"
    console.print(_table("매칭 결과", m.report))

    cat = lake.catalog()
    with console.status("eval.tx_labels 쓰는 중"):
        console.print(f"tx_labels  {lake.overwrite(cat, NAMESPACE, 'tx_labels', m.tx_labels)}")
    if m.ambiguous:
        console.print(
            "[red]매칭이 애매해 patterns는 보류, pattern_id는 비움.[/] 위 표로 처리 방식을 정한다."
        )
        return 1
    with console.status("eval.patterns 쓰는 중"):
        console.print(f"patterns   {lake.overwrite(cat, NAMESPACE, 'patterns', m.patterns)}")
    console.print(f"[green]OK[/] {time.time() - t0:,.1f}s")
    return 0


@app.command()
def labels(
    trans: TransArg,
    patterns: PatternsArg,
    check_only: Annotated[bool, typer.Option("--check", help="읽기만 하고 쓰지 않음")] = False,
) -> None:
    """세탁 라벨과 Patterns 사건을 Iceberg eval 네임스페이스에 적재한다."""
    if check_only:
        check(trans, patterns)
        return
    raise typer.Exit(load(trans, patterns))
