"""acct.features 점검: 알려진 거래를 tx.raw에 보내고 Flink(03_features)가 낸 특징을 기대값과 비교.
실행: make features-smoke  (stream 프로필과 03 잡이 떠 있을 때)
거래 시각은 max(tx.raw 마지막 거래, Flink 워터마크) + 2일의 0시.
늦은 거래로 버려지지 않고, 옛 거래가 창에 안 섞인다.
tx_id는 재생기 행 번호와 겹치지 않게 음수(kafka_smoke와 같음).
마지막 거래는 창을 닫기 위한 것이라 기대값에 없다. 워터마크가 파티션별이라 파티션마다 보낸다.
"""

import json
import random
import sys
import time
from datetime import UTC, datetime, timedelta
from urllib.request import urlopen

from kafka import KafkaConsumer, KafkaProducer, TopicPartition

BOOTSTRAP = "localhost:9094"
FLINK = "http://localhost:8081"
FIRST_TS = datetime(2022, 9, 20)  # tx.raw가 비어 있을 때. IBM 데이터(~09-18) 뒤
A, C, X, Z = "8000TESTA", "8000TESTC", "8000TESTX", "8000TESTZ"

# (시각 오프셋, 보낸 계좌, 받은 계좌, 금액, 통화)
TX = [
    (timedelta(hours=0), A, X, "9500.00", "US Dollar"),
    (timedelta(hours=1), A, X, "9800.00", "US Dollar"),
    (timedelta(hours=2), X, C, "10000.00", "US Dollar"),
    (timedelta(hours=2, minutes=30), C, X, "9900.00", "US Dollar"),
    (timedelta(hours=3), A, X, "100.00", "Euro"),  # 달러 아님 → 건수엔 들고 금액엔 안 듦(ADR 0010)
    (timedelta(hours=25), A, X, "500.00", "US Dollar"),  # 첫 거래는 24시간 지나 빠짐
    (timedelta(hours=27), Z, Z, "1.00", "US Dollar"),  # 창 닫기용 (마지막)
]
# (계좌, 시각 오프셋) → (cnt_24h, sum_24h, cnt_under_threshold_24h, rapid_out_ratio_2h)
EXPECTED = {
    (A, timedelta(hours=0)): (1, 9500.0, 1, 1.0),
    (A, timedelta(hours=1)): (2, 19300.0, 2, 1.0),
    (C, timedelta(hours=2)): (0, 0.0, 0, 0.0),
    (C, timedelta(hours=2, minutes=30)): (1, 9900.0, 1, round(9900 / 19900, 4)),
    (A, timedelta(hours=3)): (3, 19300.0, 2, 1.0),  # 유로 건은 cnt에만
    (A, timedelta(hours=25)): (3, 10300.0, 1, 1.0),
}


def consumer(topic: str) -> KafkaConsumer:
    c = KafkaConsumer(
        bootstrap_servers=BOOTSTRAP, value_deserializer=lambda b: json.loads(b.decode())
    )
    c.assign([TopicPartition(topic, p) for p in c.partitions_for_topic(topic)])
    return c


def last_ts(c: KafkaConsumer, field: str) -> datetime | None:
    """각 파티션의 마지막 메시지 중 가장 늦은 시각."""
    found = []
    for tp, end in c.end_offsets(c.assignment()).items():
        if end == 0:
            continue
        c.seek(tp, end - 1)
        found += [
            datetime.fromisoformat(r.value[field]) for rs in c.poll(2000).values() for r in rs
        ]
    return max(found, default=None)


def flink_watermark() -> datetime | None:
    """돌고 있는 03 잡의 현재 워터마크(연산자 중 가장 늦은 것). 잡이 없으면 None."""

    def get(path: str):
        with urlopen(f"{FLINK}{path}", timeout=5) as r:
            return json.load(r)

    jobs = [
        j
        for j in get("/jobs/overview")["jobs"]
        if j["state"] == "RUNNING" and "acct_features" in j["name"]
    ]
    marks = [
        int(w["value"])
        for j in jobs
        for v in get(f"/jobs/{j['jid']}")["vertices"]
        for w in get(f"/jobs/{j['jid']}/vertices/{v['id']}/watermarks")
    ]
    marks = [m for m in marks if m > 0]
    return datetime.fromtimestamp(max(marks) / 1000, UTC).replace(tzinfo=None) if marks else None


def message(ts: datetime, src: str, dst: str, amt: str, cur: str) -> dict:
    return {
        "tx_id": -random.randrange(1, 10**9),
        "ts": ts.isoformat(),
        "from_bank": "001",
        "from_account": src,
        "to_bank": "002",
        "to_account": dst,
        "amount_paid": amt,
        "currency_paid": cur,
        "amount_received": amt,
        "currency_received": cur,
        "channel": "Wire",
    }


def send(base: datetime) -> None:
    producer = KafkaProducer(
        bootstrap_servers=BOOTSTRAP,
        key_serializer=lambda k: k.encode(),
        value_serializer=lambda v: json.dumps(v).encode(),
    )
    *txs, (dt, src, dst, amt, cur) = TX
    for dt_i, src_i, dst_i, amt_i, cur_i in txs:
        producer.send("tx.raw", key=src_i, value=message(base + dt_i, src_i, dst_i, amt_i, cur_i))
    for p in producer.partitions_for("tx.raw"):
        producer.send("tx.raw", key=src, value=message(base + dt, src, dst, amt, cur), partition=p)
    producer.flush()
    print(f"sent   거래 {len(TX)}건, 기준 시각 {base.isoformat()}")


def main() -> int:
    # 파일이 시간순이 아니면 마지막 메시지보다 워터마크가 늦을 수 있어 둘 중 늦은 쪽을 쓴다.
    seen = [t for t in (last_ts(consumer("tx.raw"), "ts"), flink_watermark()) if t]
    # +2일 0시: 지난 거래가 모두 24시간 밖에 놓인다
    base = (max(seen) + timedelta(days=2)).replace(hour=0, minute=0) if seen else FIRST_TS
    c = consumer("acct.features")
    c.seek_to_end()
    send(base)

    want = {(acct, (base + dt).isoformat()): exp for (acct, dt), exp in EXPECTED.items()}
    got: dict = {}
    deadline = time.time() + 60
    while time.time() < deadline and len(got) < len(want):
        for rs in c.poll(1000).values():
            for r in rs:
                v = r.value
                if (v["account"], v["window_end"]) in want:
                    ratio = round(v["rapid_out_ratio_2h"], 4)
                    got[(v["account"], v["window_end"])] = (
                        v["cnt_24h"],
                        float(v["sum_24h"]),
                        v["cnt_under_threshold_24h"],
                        ratio,
                    )

    ok = True
    print(f"{'account':10} {'window_end':20} {'기대':>30} {'실제':>30}")
    for key, exp in want.items():
        g = got.get(key)
        ok &= g == exp
        mark = "" if g == exp else "  <- 다름"
        print(f"{key[0]:10} {key[1]:20} {str(exp):>30} {str(g):>30}{mark}")
    print("OK" if ok else "FAIL: 기대값과 다름 또는 60초 안에 못 받음 (make flink-jobs 확인)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
