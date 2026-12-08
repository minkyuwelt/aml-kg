"""KYC 적재기 CLI. 예: uv run aml-kyc <accounts.csv> (make kyc)

--check  앞 1,000행만 읽어 유형별 수와 합성 표본 5명을 보인다(쓰지 않음).
본 실행은 accounts 전체를 읽어 aml 네임스페이스의 표 넷(accounts, kyc_*)을 덮어쓴다.
"""

import time
from pathlib import Path
from typing import Annotated

import pyarrow.compute as pc
import typer
from rich.console import Console
from rich.table import Table

from aml_kg import lake
from aml_kg.kyc.accounts import read_accounts
from aml_kg.kyc.schema import NAMESPACE
from aml_kg.kyc.synth import synthesize

CHECK_ROWS = 1000
SAMPLE_COLUMNS = ("entity_id", "kind", "name", "dob", "nationality")
app = typer.Typer(add_completion=False)
console = Console()

AccountsArg = Annotated[
    Path, typer.Argument(exists=True, dir_okay=False, help="HI-Small_accounts.csv")
]


def _counts(title: str, rows: dict) -> Table:
    table = Table(title=title)
    table.add_column("항목")
    table.add_column("값", justify="right")
    for k, v in rows.items():
        table.add_row(k, f"{v:,}" if isinstance(v, int) else str(v))
    return table


def check(path: Path) -> None:
    acc = read_accounts(path, limit=CHECK_ROWS)
    kinds = pc.value_counts(acc["entity_kind"]).to_pylist()
    console.print(
        _counts(f"앞 {acc.num_rows:,}행 유형별 계좌 수", {k["values"]: k["counts"] for k in kinds})
    )
    customers, persons, systems = synthesize(acc)
    sample = Table(title="합성 표본 (전부 가짜)")
    for c in SAMPLE_COLUMNS:
        sample.add_column(c)
    for r in customers.slice(0, 5).to_pylist():
        sample.add_row(*(str(r[c]) for c in SAMPLE_COLUMNS))
    console.print(sample)
    console.print(
        f"[green]OK[/] 주체 {customers.num_rows + systems.num_rows:,}, 대표자 {persons.num_rows:,}"
    )


def load(path: Path) -> None:
    t0 = time.time()
    with console.status("accounts 읽는 중"):
        acc = read_accounts(path)
    with console.status("합성 KYC 만드는 중"):
        customers, persons, systems = synthesize(acc)
    cat = lake.catalog()
    tables = (
        ("accounts", acc),
        ("kyc_customers", customers),
        ("kyc_persons", persons),
        ("kyc_system_entities", systems),
    )
    for name, data in tables:
        with console.status(f"aml.{name} 쓰는 중"):
            location = lake.overwrite(cat, NAMESPACE, name, data)
        console.print(f"{name:20} {data.num_rows:>9,}  {location}")
    console.print(f"[green]OK[/] {time.time() - t0:,.1f}s")


@app.command()
def kyc(
    accounts: AccountsArg,
    check_only: Annotated[bool, typer.Option("--check", help="읽기만 하고 쓰지 않음")] = False,
) -> None:
    """accounts CSV를 적재하고 주체마다 합성 KYC를 만들어 aml 네임스페이스에 쓴다."""
    check(accounts) if check_only else load(accounts)
