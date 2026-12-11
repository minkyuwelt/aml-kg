"""탐지 CLI. 예: uv run aml-detect xgb --sample (make detect-sample)

xgb  XGBoost 기준선. --no-graph면 특징 표 9열만(xgb_tabular), 기본은 Neo4j 속성 2열 추가(xgb_graph).
     --check   특징 표·라벨·Neo4j 속성 수만 보고 끝(쓰지 않음)
     --sample  앞 10만 행으로 학습·점수까지, alerts에는 쓰지 않음
"""

import time
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from aml_kg.detect import data, labels, xgb

app = typer.Typer(add_completion=False)
console = Console()
Check = Annotated[bool, typer.Option("--check", help="입력 점검만")]
Sample = Annotated[bool, typer.Option("--sample", help="앞 10만 행, 쓰지 않음")]
Graph = Annotated[
    bool, typer.Option("--graph/--no-graph", help="Neo4j pagerank·커뮤니티 크기 포함")
]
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
def xgb_cmd(check_only: Check = False, sample: Sample = False, graph: Graph = True) -> None:
    """XGBoost로 평가 기간 (계좌, 날짜) 점수를 매겨 aml.alerts에 쓴다. make features 뒤에."""
    t0 = time.time()
    name = "xgb_graph" if graph else "xgb_tabular"
    with console.status("특징 표·라벨 읽는 중"):
        m = data.load(graph, SAMPLE_ROWS if sample else 0)
        laundering = labels.laundering_keys()
        y = labels.attach(m.keys, laundering)
    is_eval = m.is_eval
    info = {
        "모델": name, "행(학습 / 평가)": f"{(~is_eval).sum():,} / {is_eval.sum():,}",
        "라벨 1(학습 / 평가)": f"{int(y[~is_eval].sum()):,} / {int(y[is_eval].sum()):,}",
        "특징 열": len(m.columns),
        "특징 표에 없는 세탁 사건(달러 외)": labels.unreachable_patterns(m.keys, laundering),
    }  # fmt: skip
    console.print(_table("사전 점검", info))
    if check_only:
        return console.print("[green]OK[/]")
    with console.status("학습 중"):
        model = xgb.fit(m.x[~is_eval], y[~is_eval])
    out = xgb.alerts(model, m, name, xgb.tx_snapshot_id())
    score = out["score"].to_numpy()
    rows = {
        "경보 행 = 평가 행": f"{out.num_rows:,} = {int(is_eval.sum()):,}",
        "점수 범위": f"{score.min():.3f} ~ {score.max():.3f}",
        "평균 점수(라벨 1 / 0)": _means(score, y[is_eval]),
    }
    top = list(xgb.importance(model, m.columns).items())[:5]
    rows["중요도 상위 5(gain)"] = ", ".join(f"{k} {v:,.0f}" for k, v in top)
    if not sample:
        rows["aml.alerts"] = xgb.publish(out, name)
    console.print(_table(f"끝 검증 ({time.time() - t0:,.1f}s{', 표본' if sample else ''})", rows))
    ok = out.num_rows == int(is_eval.sum()) > 0 and 0 <= score.min() <= score.max() <= 1
    console.print("[green]통과[/]" if ok else "[red]미달[/]")
    if not sample:
        console.print(f"채점: make eval-hit A=--model={name}")
    raise typer.Exit(0 if ok else 1)
