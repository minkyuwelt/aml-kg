"""평가 CLI. 예: uv run aml-eval split (make eval-split)

split  eval.tx_labels·eval.patterns·aml.transactions(ts)를 읽어 분할 결과와 경보 예산을 표로.
"""

import time

import pyarrow.compute as pc
import typer
from rich.console import Console
from rich.table import Table

from aml_kg.eval import lake
from aml_kg.eval.split import EVAL_START, MAIN_BUDGET, split

app = typer.Typer(add_completion=False)
console = Console()


@app.callback()
def main() -> None:
    """평가 명령 묶음(split, 앞으로 hit-rate·str-metrics)."""


def _table(title: str, columns: list[str], rows: list[list]) -> Table:
    table = Table(title=title)
    for i, c in enumerate(columns):
        table.add_column(c, justify="left" if i == 0 else "right")
    for r in rows:
        table.add_row(*(f"{v:,}" if isinstance(v, int) else str(v) for v in r))
    return table


@app.command("split")
def split_cmd() -> None:
    """시간 분할(학습 < 09-08 ≤ 평가)과 경보 예산 N을 출력한다. 쓰지 않는다."""
    t0 = time.perf_counter()
    labels = lake.read("eval", "tx_labels")
    patterns = lake.read("eval", "patterns")
    tx_ts = lake.read("aml", "transactions", ("tx_id", "ts"))
    s = split(labels, patterns, tx_ts)
    day = EVAL_START.date()
    console.print(
        _table(
            f"시간 분할 · 평가 시작 {day}",
            ["구간", "거래", "라벨 1", "사건"],
            [
                [
                    "학습",
                    s.train_tx,
                    s.train_laundering,
                    s.patterns.num_rows - pc_sum(s.patterns["in_eval"]),
                ],
                ["평가", s.eval_tx, s.eval_laundering, pc_sum(s.patterns["in_eval"])],
                ["걸친 사건", "", "", pc_sum(s.patterns["straddles"])],
                [
                    "주 표 사건 (평가 − 걸침)",
                    "",
                    "",
                    pc_sum(s.patterns["in_eval"]) - pc_sum(s.patterns["straddles"]),
                ],
            ],
        )
    )
    console.print(
        _table(
            "패턴별 사건",
            ["pattern_type", "전체", "평가", "걸침"],
            [list(r.values()) for r in s.by_type().to_pylist()],
        )
    )
    budgets = [[f"{m}배{' (주 표)' if m == MAIN_BUDGET else ''}", n] for m, n in s.budgets.items()]
    console.print(_table("경보 예산 N = 평가 라벨 1 거래 × 배수", ["배수", "N"], budgets))
    console.print(f"[green]OK[/] {time.perf_counter() - t0:.1f}s")


def pc_sum(col) -> int:
    return pc.sum(col).as_py() or 0
