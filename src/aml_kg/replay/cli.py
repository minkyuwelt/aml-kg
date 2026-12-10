"""재생기 CLI. 예: uv run aml-replay data/raw/ibm-aml/HI-Small_Trans.csv --limit 10000

--check   머리글을 확인하고 시간순 앞 100건을 변환해 보고 보내지 않는다(정렬 때문에 수 초).
--resume  data/replay.state에 적힌 "보낸 건수" 다음 거래부터 이어 보낸다.
"""

import json
import time
from decimal import Decimal
from pathlib import Path
from typing import Annotated

import typer
from kafka import KafkaProducer
from rich.console import Console
from rich.progress import track
from rich.table import Table

from aml_kg.replay.reader import read_tx
from aml_kg.settings import settings

STATE = Path("data/replay.state")
FLUSH_EVERY = 10_000
CHECK_ROWS = 100

app = typer.Typer(add_completion=False)
console = Console()


def check_csv(csv: Path) -> None:
    rows = list(read_tx(csv, limit=CHECK_ROWS))
    for tx in rows:
        Decimal(tx["amount_paid"]), Decimal(tx["amount_received"])
    console.print_json(json.dumps(rows[0]))
    console.print(f"[green]OK[/] 머리글 일치, 시간순 앞 {len(rows)}건 변환·금액 형식 확인")


def send(csv: Path, start: int, limit: int) -> None:
    producer = KafkaProducer(
        bootstrap_servers=settings.kafka_bootstrap,
        acks="all",
        linger_ms=20,
        key_serializer=str.encode,
        value_serializer=lambda v: json.dumps(v).encode(),
    )
    errors: list[Exception] = []
    sent = 0
    t0 = time.time()
    total = limit or None
    for tx in track(read_tx(csv, start, limit), total=total, description="replay", console=console):
        # 키 = 보낸 계좌. 같은 계좌의 거래는 같은 파티션에 순서대로 들어간다.
        producer.send(settings.tx_topic, key=tx["from_account"], value=tx).add_errback(
            errors.append
        )
        sent += 1
        if sent % FLUSH_EVERY == 0:
            producer.flush()
            if errors:
                raise RuntimeError(f"Kafka 전송 실패: {errors[0]}")
            STATE.write_text(str(start + sent - 1))
    producer.flush()
    if sent:
        STATE.write_text(str(start + sent - 1))
    took = time.time() - t0

    table = Table(title="replay 결과")
    table.add_column("항목")
    table.add_column("값", justify="right")
    table.add_row("보낸 건수", f"{sent:,}")
    table.add_row("시간순 위치", f"{start:,} ~ {start + sent - 1:,}" if sent else "-")
    table.add_row("걸린 시간", f"{took:,.1f}s")
    table.add_row("초당 건수", f"{sent / took:,.0f}" if took else "-")
    table.add_row("Kafka", f"{settings.kafka_bootstrap} / {settings.tx_topic}")
    console.print(table)


@app.command()
def replay(
    csv: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="HI-Small_Trans.csv 경로")
    ],
    limit: Annotated[int, typer.Option(help="보낼 건수. 0이면 끝까지")] = 0,
    check: Annotated[bool, typer.Option("--check", help="형식만 확인, 보내지 않음")] = False,
    resume: Annotated[bool, typer.Option("--resume", help="마지막 성공 위치 다음부터")] = False,
) -> None:
    """IBM HI-Small 거래 CSV를 시간순으로 tx.raw에 재생한다. 라벨은 싣지 않는다."""
    if check:
        check_csv(csv)
        return
    start = int(STATE.read_text()) + 1 if resume and STATE.exists() else 1
    send(csv, start, limit)
