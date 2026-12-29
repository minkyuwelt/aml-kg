"""규칙 Cypher 4개(ADR 0016): 세탁 패턴 모양을 Neo4j에서 직접 찾는 비교군 탐지기.

CYCLE          A→…→A 3~6단계, 거래가 시간 순서대로 이어지고 첫·끝 거래 차이 7일 이내.
FAN_OUT        한 계좌가 같은 날(UTC) 서로 다른 계좌 K_FAN개 이상으로 송금.
FAN_IN         그 반대. 같은 날 서로 다른 계좌 K_FAN개 이상에서 수신.
GATHER_SCATTER 같은 날 K_GS개 이상에서 받은 뒤, 마지막 수신 48시간 안에 K_GS개 이상으로 송금.
BIPARTITE·STACK·SCATTER-GATHER·RANDOM은 규칙으로 안 적는다(ADR 0016). 매개변수는 미리 고정.
결과는 (계좌, 날짜)마다 걸린 규칙과 거래 id → aml.alerts model="rules". 라벨은 읽지 않는다.
CYCLE은 느려서 계좌 CHUNK개 구간으로 나눠 돌리고 구간마다 data/rules/cycle.jsonl에 적는다(--resume).
"""

import json
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pyarrow as pa

from aml_kg.eval.split import EVAL_START

MODEL = "rules"
# 문턱의 근거: 학습 기간 사건 집계(docs/runs/2026-12-29-rule-thresholds-mac.md). 낮추면 세탁은 더
# 잡지만 경보가 예산을 넘는다(K_FAN 4면 FAN-OUT 경보 11배). CYCLE_DAYS 7은 세탁 순환 전부 4일 안.
K_FAN = 8  # 하루 상대 계좌 수
K_GS = 4  # 모았다 흩기의 들어온·나간 상대 계좌 수
CYCLE_HOPS = (3, 6)
CYCLE_DAYS = 7
GS_HOURS = 48
CHUNK = 10_000  # CYCLE 한 구간의 계좌 수(표본 크기와 같다)
CHECKPOINT = Path("data/rules/cycle.jsonl")
HUB_OUT = 1000  # 평가 기간에 이보다 많이 보낸 계좌는 CYCLE 경로에서 뺀다(ADR 0018)
# $start 이후 거래만. $limit은 표본(시작 계좌 수)용, 0이면 전체.
FAN_OUT = """MATCH (a:Account) WITH a ORDER BY a.id LIMIT $limit
MATCH (a)-[s:SENT]->(b:Account) WHERE s.ts >= localdatetime($start)
WITH a, date(s.ts) AS day, collect(DISTINCT b.id) AS peers, collect(s.tx_id) AS txs
WHERE size(peers) >= $k
RETURN a.id AS account, day, txs"""
FAN_IN = FAN_OUT.replace("(a)-[s:SENT]->(b:Account)", "(a)<-[s:SENT]-(b:Account)")
GATHER_SCATTER = """MATCH (a:Account) WITH a ORDER BY a.id LIMIT $limit
MATCH (x:Account)-[i:SENT]->(a) WHERE i.ts >= localdatetime($start)
WITH a, date(i.ts) AS day, collect(DISTINCT x.id) AS froms,
     collect(i.tx_id) AS ins, max(i.ts) AS last_in
WHERE size(froms) >= $k
MATCH (a)-[o:SENT]->(y:Account) WHERE o.ts > last_in AND o.ts <= last_in + duration({hours: $hours})
WITH a, day, ins, collect(DISTINCT y.id) AS tos, collect(o.tx_id) AS outs
WHERE size(tos) >= $k
RETURN a.id AS account, day, ins + outs AS txs"""
# 가변 길이 경로는 Neo4j 5 정량 경로 패턴(QPP). 단계마다 "첫 거래 이후 $days일 안"으로 잘라
# 펼치는 도중에 가지치기한다(전부 펼친 뒤 거르면 허브 계좌에서 폭발, docs/runs 2026-12-22).
# 시작점 고정: 순환 안에서 id가 가장 작은 계좌(a)에서만 출발한다(y.id >= a.id). 같은 순환을
# 노드 수만큼 중복 탐색하지 않는다. 결과는 Neo4j 안에서 (계좌, 날짜)로 합쳐 행 수를 줄인다.
_HOPS = f"{{{CYCLE_HOPS[0] - 1},{CYCLE_HOPS[1] - 1}}}"  # 첫 간선 제외 → {2,5}
CYCLE = f"""MATCH (a:Account) WITH a ORDER BY a.id SKIP $offset LIMIT $limit
MATCH (a)-[first:SENT]->(b:Account) WHERE first.ts >= localdatetime($start)
  AND NOT a.id IN $hubs AND NOT b.id IN $hubs AND b.id > a.id
WITH a, b, first, first.ts AS t0, first.ts + duration({{days: $days}}) AS deadline
MATCH p = (b) ((x)-[r:SENT]->(y)
  WHERE r.ts > t0 AND r.ts <= deadline AND NOT y.id IN $hubs AND y.id >= a.id){_HOPS} (a)
WITH first, [first] + relationships(p) AS rs
WHERE all(i IN range(0, size(rs) - 2) WHERE rs[i].ts < rs[i + 1].ts)
UNWIND rs AS r
WITH startNode(r).id AS account, date(r.ts) AS day, rs
UNWIND rs AS x
RETURN account, day, collect(DISTINCT x.tx_id) AS txs"""
HUBS = """MATCH (a:Account)-[s:SENT]->() WHERE s.ts >= localdatetime($start)
WITH a, count(s) AS d WHERE d > $cap RETURN collect(a.id) AS ids"""
RULES = {"CYCLE": CYCLE, "FAN_OUT": FAN_OUT, "FAN_IN": FAN_IN, "GATHER_SCATTER": GATHER_SCATTER}
NO_LIMIT = 2**62  # Cypher LIMIT은 0이 "없음"이 아니라 "0건"이라 큰 수로


@dataclass(frozen=True)
class Hit:
    rule: str
    account: str
    day: date
    tx_ids: tuple[str, ...]


def params(limit: int = 0, hubs: list[str] = (), offset: int = 0) -> dict:
    return {
        "start": EVAL_START.isoformat(), "limit": limit or NO_LIMIT, "k": K_FAN,
        "hours": GS_HOURS, "days": CYCLE_DAYS, "hubs": list(hubs), "offset": offset,
    }  # fmt: skip


def hubs(driver, start: datetime = EVAL_START) -> list[str]:
    """평가 기간 출차수가 HUB_OUT을 넘는 계좌 id. CYCLE이 지나가지 않을 통로 계좌(ADR 0018)."""
    return driver.execute_query(HUBS, start=start.isoformat(), cap=HUB_OUT)[0][0]["ids"]


def run_rule(
    driver, name: str, limit: int = 0, hubs: list[str] = (), offset: int = 0
) -> tuple[list[Hit], float]:
    """규칙 하나를 돌려 적중 목록과 걸린 초. GATHER_SCATTER는 k가 다르다."""
    p = params(limit, hubs, offset)
    if name == "GATHER_SCATTER":
        p["k"] = K_GS
    t0 = time.perf_counter()
    records, _, _ = driver.execute_query(RULES[name], **p)
    hits = [
        Hit(name, r["account"], r["day"].to_native(), tuple(str(t) for t in r["txs"]))
        for r in records
    ]
    return hits, time.perf_counter() - t0


def account_count(driver) -> int:
    return driver.execute_query("MATCH (a:Account) RETURN count(a) AS n")[0][0]["n"]


def offsets(total: int, size: int = CHUNK) -> list[int]:
    """계좌 total개를 size개 구간으로 나눈 시작 위치들."""
    return list(range(0, total, size))


def load_checkpoint() -> tuple[set[int], list[Hit]]:
    """끝난 구간 offset들과 거기서 나온 적중. 파일이 없으면 빈 값."""
    done, hits = set(), []
    if not CHECKPOINT.exists():
        return done, hits
    for line in CHECKPOINT.read_text().splitlines():
        row = json.loads(line)
        done.add(row["offset"])
        hits += [Hit("CYCLE", a, date.fromisoformat(d), tuple(t)) for a, d, t in row["hits"]]
    return done, hits


def save_chunk(offset: int, hits: list[Hit]) -> None:
    CHECKPOINT.parent.mkdir(parents=True, exist_ok=True)
    row = {"offset": offset, "hits": [[h.account, h.day.isoformat(), list(h.tx_ids)] for h in hits]}
    with CHECKPOINT.open("a") as f:
        f.write(json.dumps(row) + "\n")


def run_cycle(driver, hubs: list[str], resume: bool, on_chunk=None) -> tuple[list[Hit], float]:
    """CYCLE을 구간별로 돌려 구간마다 체크포인트. resume이면 끝난 구간은 건너뛴다."""
    done, hits = load_checkpoint() if resume else (set(), [])
    if not resume and CHECKPOINT.exists():
        CHECKPOINT.unlink()
    t0 = time.perf_counter()
    for off in offsets(account_count(driver)):
        if off in done:
            continue
        found, _ = run_rule(driver, "CYCLE", CHUNK, hubs, off)
        save_chunk(off, found)
        hits += found
        if on_chunk:
            on_chunk()
    return hits, time.perf_counter() - t0


def aggregate(hits: list[Hit]) -> dict[tuple[str, date], tuple[set[str], set[str]]]:
    """(계좌, 날짜) → (걸린 규칙들, 거래 id들). 같은 순환이 여러 시작점에서 나와도 한 번."""
    out: dict = defaultdict(lambda: (set(), set()))
    for h in hits:
        rules, txs = out[(h.account, h.day)]
        rules.add(h.rule)
        txs.update(h.tx_ids)
    return out


def score(rules: set[str], txs: set[str]) -> float:
    """걸린 규칙 수가 주, 거래 수가 동점 처리. 예산 N 안에 들어가는 순서를 정하려는 것뿐이다."""
    return len(rules) + min(len(txs), 999) / 1000


def alerts(hits: list[Hit], snapshot_id: int) -> pa.Table:
    """aml.alerts 모양. evidence_ids는 tx:… 와 rule:… 를 합친다. 비면 예외."""
    agg = aggregate(hits)
    if not agg:
        raise ValueError("규칙에 걸린 (계좌, 날짜)가 없다")
    keys = sorted(agg)
    return pa.table(
        {
            "model": pa.array([MODEL] * len(keys), pa.string()),
            "account": pa.array([k[0] for k in keys], pa.string()),
            "alert_date": pa.array([k[1] for k in keys], pa.date32()),
            "score": pa.array([score(*agg[k]) for k in keys], pa.float64()),
            "tier": pa.array([None] * len(keys), pa.string()),
            "evidence_ids": pa.array(
                [
                    sorted(f"rule:{r}:{k[0]}:{k[1]}" for r in agg[k][0])
                    + sorted(f"tx:{t}" for t in agg[k][1])
                    for k in keys
                ],
                pa.list_(pa.string()),
            ),
            "snapshot_id": pa.array([snapshot_id] * len(keys), pa.int64()),
        }
    )
