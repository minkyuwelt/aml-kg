"""Kafka 연결 점검: tx.raw에 메시지 1건 보내고 다시 읽는다.
실행: uv run python scripts/kafka_smoke.py  (맥에서, stream 프로필이 떠 있을 때)
메시지 모양은 docs/architecture.md 5.1 tx.raw 계약(11필드).
tx_id는 재생기가 붙이는 행 번호와 겹치지 않게 음수.
"""

import json
import random
import sys
import time

from kafka import KafkaConsumer, KafkaProducer

BOOTSTRAP = "localhost:9094"
TOPIC = "tx.raw"


def main() -> int:
    tx_id = -random.randrange(1, 10**9)
    msg = {
        "tx_id": tx_id,
        "ts": "2022-09-01T00:20:00",
        "from_bank": "010",
        "from_account": "8000EBD30",
        "to_bank": "001",
        "to_account": "8000F5340",
        "amount_paid": 3697.34,
        "currency_paid": "US Dollar",
        "amount_received": 3697.34,
        "currency_received": "US Dollar",
        "channel": "Cheque",
    }

    producer = KafkaProducer(
        bootstrap_servers=BOOTSTRAP,
        key_serializer=lambda k: k.encode(),
        value_serializer=lambda v: json.dumps(v).encode(),
    )
    # 키 = 보낸 계좌 → 같은 계좌의 거래는 같은 파티션으로 (순서 보장)
    meta = producer.send(TOPIC, key=msg["from_account"], value=msg).get(timeout=10)
    producer.flush()
    print(f"sent   tx_id={tx_id} partition={meta.partition} offset={meta.offset}")

    consumer = KafkaConsumer(
        TOPIC,
        bootstrap_servers=BOOTSTRAP,
        group_id=f"smoke-{tx_id}",
        auto_offset_reset="earliest",
        value_deserializer=lambda b: json.loads(b.decode()),
        consumer_timeout_ms=10000,
    )
    t0 = time.time()
    for rec in consumer:
        if rec.value.get("tx_id") == tx_id:
            elapsed = time.time() - t0
            print(f"recv   tx_id={tx_id} partition={rec.partition} offset={rec.offset}")
            print(f"       took {elapsed:.1f}s")
            print("OK")
            return 0
    print("FAIL: 보낸 메시지를 10초 안에 못 읽음")
    return 1


if __name__ == "__main__":
    sys.exit(main())
