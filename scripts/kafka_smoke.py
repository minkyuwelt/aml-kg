"""Kafka 연결 점검: tx.raw에 메시지 1건 보내고 다시 읽는다.
실행: uv run python scripts/kafka_smoke.py  (맥에서, kafka 프로필이 떠 있을 때)
"""

import json
import sys
import time
import uuid

from kafka import KafkaConsumer, KafkaProducer

BOOTSTRAP = "localhost:9094"
TOPIC = "tx.raw"


def main() -> int:
    tx_id = str(uuid.uuid4())[:8]
    msg = {
        "tx_id": tx_id,
        "ts": "2026-12-03T14:02:00",
        "from": "A",
        "to": "B",
        "amount": 9800.0,
        "currency": "USD",
    }

    producer = KafkaProducer(
        bootstrap_servers=BOOTSTRAP,
        key_serializer=lambda k: k.encode(),
        value_serializer=lambda v: json.dumps(v).encode(),
    )
    # 키 = 보낸 계좌 ID → 같은 계좌의 거래는 같은 파티션으로 (순서 보장)
    meta = producer.send(TOPIC, key=msg["from"], value=msg).get(timeout=10)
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
