"""평가 CLI. 예: uv run aml-eval split (make eval-split)

split     eval.tx_labels·eval.patterns·aml.transactions(ts)를 읽어 분할 결과와 경보 예산을 표로.
hit-rate  경보 표(parquet 또는 aml.alerts)를 받아 패턴별 사건 적중률@예산 주 표·보조 표(ADR 0009).
misses    주 예산에서 못 잡은 사건마다 거래(달러)·특징 표 행·최고 점수·등수. "왜 못 잡았나"용.
"""

import time
from pathlib import Path
from typing import Annotated

import pyarrow.compute as pc
import pyarrow.parquet as pq
import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.eval import hit_rate
from aml_kg.eval.split import EVAL_START, MAIN_BUDGET, split

app = typer.Typer(add_completion=False)
console = Console()


@app.callback()
def main() -> None:
    """평가 명령 묶음(split, hit-rate, 앞으로 str-metrics)."""


def _table(title: str, columns: list[str], rows: list[list]) -> Table:
    table = Table(title=title)
    for i, c in enumerate(columns):
        table.add_column(c, justify="left" if i == 0 else "right")
    for r in rows:
        table.add_row(*(_fmt(v) for v in r))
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


def _fmt(v) -> str:
    return f"{v:,}" if isinstance(v, int) else f"{v:.2f}" if isinstance(v, float) else str(v)


TX_COLUMNS = ("tx_id", "ts", "from_bank", "from_account", "to_bank", "to_account")
Alerts = Annotated[str, typer.Option(help="경보 parquet 경로. 비우면 Iceberg aml.alerts")]
Model = Annotated[str, typer.Option(help="aml.alerts에서 이 model 행만(parquet에는 적용 안 함)")]


def _hit_rows(rows: list[dict]) -> list[list]:
    return [
        [
            r["pattern_type"],
            r["eval"],
            r["hit"],
            f"{r['rate']:.0%} [{r['low']:.0%}, {r['high']:.0%}]",
        ]
        for r in rows
    ]


@app.command("hit-rate")
def hit_rate_cmd(alerts: Alerts = "", model: Model = "xgb_graph") -> None:
    """패턴별 사건 적중률@경보 예산. 주 표 = 걸친 사건 제외·2배 예산, 보조 = 전부·예산별."""
    t0 = time.perf_counter()
    a = pq.read_table(Path(alerts)) if alerts else _alerts_of(model)
    labels = lake.read("eval", "tx_labels")
    tx = lake.read("aml", "transactions", TX_COLUMNS)
    s = split(labels, lake.read("eval", "patterns"), tx.select(["tx_id", "ts"]))
    r = hit_rate.report(s, a, hit_rate.laundering_days(labels, tx))
    cols = ["pattern_type", "평가 사건", "적중", "적중률 [Wilson 95%]"]
    n = s.budgets[MAIN_BUDGET]
    console.print(_table(f"주 표 · 걸친 사건 제외 · 예산 {n:,}", cols, _hit_rows(r["main"])))
    console.print(_table(f"보조 · 평가 사건 전부 · 예산 {n:,}", cols, _hit_rows(r["all"])))
    budgets = [[f"{m}배 ({s.budgets[m]:,})", *row[1:]] for m, row in r["budgets"].items()
               for row in [_hit_rows([row])[0]]]  # fmt: skip
    console.print(_table("예산별 전체 적중률 (걸침 제외)", ["예산", *cols[1:]], budgets))
    console.print(f"[green]OK[/] {time.perf_counter() - t0:.1f}s")


@app.command("misses")
def misses_cmd(model: Model = "xgb_graph") -> None:
    """주 예산(2배)에서 못 잡은 평가 사건 목록. 특징 표 행 0이면 시험지에 없던 사건."""
    a = _alerts_of(model)
    labels = lake.read("eval", "tx_labels")
    tx = lake.read("aml", "transactions", TX_COLUMNS + ("currency_paid", "currency_received"))
    s = split(labels, lake.read("eval", "patterns"), tx.select(["tx_id", "ts"]))
    feats = lake.read("aml", "account_day_features", ("account", "day"))
    rows = hit_rate.misses(
        s, a, hit_rate.laundering_days(labels, tx), feats, hit_rate.usd_tx(labels, tx)
    )
    n = s.budgets[MAIN_BUDGET]
    table = [
        [
            f"{r['pattern_id']}{' (걸침)' if r['straddles'] else ''}",
            r["pattern_type"],
            f"{r['tx']} ({r['usd_tx']})",
            r["feature_rows"],
            "-" if r["best_score"] is None else f"{r['best_score']:.3f} / {r['best_rank']:,}등",
        ]  # fmt: skip
        for r in rows
    ]
    cols = ["사건", "종류", "거래(달러)", "특징 표 행", "최고 점수 / 등수"]
    console.print(_table(f"못 잡은 사건 {len(rows)}개 · 예산 {n:,} · {model}", cols, table))
    none = sum(r["feature_rows"] == 0 for r in rows)
    console.print(
        f"특징 표에 행이 없는 사건 {none}개(달러 외), 점수가 낮았던 사건 {len(rows) - none}개"
    )


def _alerts_of(model: str):
    a = lake.read("aml", "alerts")
    a = a.filter(pc.equal(a["model"], model))
    if a.num_rows == 0:
        raise SystemExit(f"aml.alerts에 model = '{model}' 행이 없다. make detect-xgb 먼저")
    return a


def pc_sum(col) -> int:
    return pc.sum(col).as_py() or 0
