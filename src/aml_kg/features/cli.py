"""특징 표 CLI. 예: uv run aml-features build --sample (make features-sample)

build  Trino로 aml.account_day_features를 다시 만든다(멱등).
       --check   거래 표 행 수·날짜·금액 열에 드는 비율·기존 표만(쓰지 않음)
       --sample  첫 날짜 하루만 만들어 행 수·시간을 보고 전체 시간을 어림한다
"""

import time
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from aml_kg import features

app = typer.Typer(add_completion=False)
console = Console()
Check = Annotated[bool, typer.Option("--check", help="접속·행 수만 확인")]
Sample = Annotated[bool, typer.Option("--sample", help="첫 날짜 하루만")]


def _table(title: str, rows: dict) -> Table:
    t = Table(title=title)
    t.add_column("항목")
    t.add_column("값", justify="right")
    for k, v in rows.items():
        t.add_row(str(k), f"{v:,}" if isinstance(v, int) else str(v))
    return t


@app.callback()
def main() -> None:
    """거래 표 → (계좌, 날짜) 특징 표. query 프로필(Trino) 필요."""


@app.command("build")
def build_cmd(check_only: Check = False, sample: Sample = False) -> None:
    """aml.account_day_features를 만든다. 거래 표가 창고에 있어야 한다(2단계)."""
    conn = features.connect()
    info = features.check(conn)
    console.print(_table("사전 점검", info))
    if check_only:
        return console.print("[green]OK[/]")
    first_day = features.query(conn, "SELECT min(date(ts)) FROM transactions")[0][0]
    first = first_day if sample else None
    t0 = time.time()
    with console.status("Trino가 계산해 Iceberg에 쓰는 중"):
        written = features.build(conn, first)
    took = time.time() - t0
    want = features.expected(conn, first)
    s = features.summary(conn)
    rows = {
        "쓴 행": written, "기대(고유 계좌·날짜)": want, "null 있는 행": s["null_rows"],
        "rapid_out_ratio_2h 범위": f"{s['ratio_min']:.2f} ~ {s['ratio_max']:.2f}",
        "되돌아온 돈이 있는 행": s["roundtrip"],
    }  # fmt: skip
    console.print(_table(f"끝 검증 ({took:,.1f}s{', 표본 하루' if sample else ''})", rows))
    ok = features.passed(s, want)
    if sample:
        days = features.query(conn, "SELECT count(DISTINCT date(ts)) FROM transactions")[0][0]
        console.print(f"전체 {days}일 예상 약 {took * days / 60:,.1f}분(창 계산은 그보다 조금 더)")
    console.print("[green]통과[/]" if ok else "[red]미달[/]: 행 수·null·비율 범위를 본다")
    raise typer.Exit(0 if ok else 1)
