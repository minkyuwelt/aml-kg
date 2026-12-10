"""제재 적재기 CLI. 예: uv run aml-sanctions load <ftm.json> <pairs.json.gz> (make sanctions)

load --check  명단 앞 1만 줄의 schema별 수와 Pairs 앞 1,000쌍의 판정 비율만 보인다(쓰지 않음).
plant --check 심을 고객 5명의 전·후 이름을 보인다(쓰지 않음). 본 실행은 kyc_customers를 덮어쓴다.
"""

import time
from pathlib import Path
from typing import Annotated

import pyarrow as pa
import pyarrow.compute as pc
import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.sanctions.ftm import read_pairs, read_sanctions
from aml_kg.sanctions.plant import plant
from aml_kg.sanctions.schema import EVAL_NAMESPACE, NAMESPACE

CHECK_ENTITIES = 10_000
CHECK_PAIRS = 1_000
PREVIEW_COLUMNS = ("customer_id", "source_name", "planted_name", "variant")
app = typer.Typer(add_completion=False)
console = Console()
FileArg = Annotated[Path, typer.Argument(exists=True, dir_okay=False)]
CheckOpt = Annotated[bool, typer.Option("--check", help="읽기만 하고 쓰지 않음")]


def _counts(title: str, col: pa.ChunkedArray) -> Table:
    table = Table(title=title)
    table.add_column("값")
    table.add_column("수", justify="right")
    for r in pc.value_counts(col).to_pylist():
        table.add_row(str(r["values"]), f"{r['counts']:,}")
    return table


def _write(cat, namespace: str, name: str, data: pa.Table) -> None:
    with console.status(f"{namespace}.{name} 쓰는 중"):
        location = lake.overwrite(cat, namespace, name, data)
    console.print(f"{namespace}.{name:18} {data.num_rows:>9,}  {location}")


@app.callback()
def main() -> None:
    """OpenSanctions 명단·Pairs 적재와 심은 변형."""


@app.command()
def load(
    sanctions: FileArg,
    pairs: FileArg,
    snapshot: Annotated[str, typer.Option(help="OpenSanctions 아티팩트 ID")],
    check_only: CheckOpt = False,
) -> None:
    """명단 → aml.sanctions·sanction_names, Pairs → eval.sanction_pairs."""
    t0 = time.time()
    limits = (CHECK_ENTITIES, CHECK_PAIRS) if check_only else (None, None)
    with console.status("명단 읽는 중"):
        ents, names = read_sanctions(sanctions, snapshot, limits[0])
    with console.status("Pairs 읽는 중"):
        pair_table = read_pairs(pairs, limits[1])
    console.print(_counts(f"명단 schema별 수 (target만, {limits[0] or '전체'}줄)", ents["schema"]))
    console.print(_counts(f"Pairs 판정 ({pair_table.num_rows:,}쌍)", pair_table["judgement"]))
    console.print(
        f"이름 {names.num_rows:,}개, 엔티티당 {names.num_rows / max(ents.num_rows, 1):.1f}"
    )
    if not check_only:
        cat = lake.catalog()
        _write(cat, NAMESPACE, "sanctions", ents)
        _write(cat, NAMESPACE, "sanction_names", names)
        _write(cat, EVAL_NAMESPACE, "sanction_pairs", pair_table)
    console.print(f"[green]OK[/] {time.time() - t0:,.1f}s")


@app.command("plant")
def plant_cmd(
    n: Annotated[int, typer.Option(help="심을 고객 수")] = 300,
    check_only: CheckOpt = False,
) -> None:
    """kyc_customers N명의 이름을 제재 이름 변형으로 바꾸고 정답을 eval.planted_matches에 쓴다."""
    with console.status("창고에서 고객·명단 읽는 중"):
        customers = lake.read(NAMESPACE, "kyc_customers")
        sanctions = lake.read(NAMESPACE, "sanctions")
        names = lake.read(NAMESPACE, "sanction_names")
    new_customers, planted = plant(customers, sanctions, names, n)
    preview = Table(title="심은 변형 표본 (고객은 가짜, 제재 이름은 공개 명단)")
    for c in PREVIEW_COLUMNS:
        preview.add_column(c)
    for r in planted.slice(0, 5).to_pylist():
        preview.add_row(*(str(r[c]) for c in PREVIEW_COLUMNS))
    console.print(preview)
    console.print(_counts("변형별 수", planted["variant"]))
    if not check_only:
        cat = lake.catalog()
        _write(cat, NAMESPACE, "kyc_customers", new_customers)
        _write(cat, EVAL_NAMESPACE, "planted_matches", planted)
    console.print(f"[green]OK[/] 고객 {customers.num_rows:,}명 중 {planted.num_rows:,}명에 심음")
