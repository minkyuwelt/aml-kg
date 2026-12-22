"""조사 도구 6개(ADR 0014). 전부 Fact 목록을 돌려주고 비면 예외. 쓰기는 save_str_draft뿐.

IO 함수(get_alert, match_patterns, get_neighbors, check_sanctions, run_cypher_readonly,
save_str_draft)와 모양 함수(alert_facts, pattern_facts, neighbor_facts, sanction_facts, …)를 나눠
모양 함수만 장난감으로 테스트한다.
"""

import hashlib
import json
import re
import warnings
from datetime import UTC, date, datetime

import pyarrow as pa
from neo4j import Driver, RoutingControl
from pyiceberg.exceptions import NoSuchTableError

from aml_kg import lake
from aml_kg.agent.facts import Fact, require, review, sentences
from aml_kg.detect import rules
from aml_kg.detect.data import TABLE
from aml_kg.eval.split import DEFAULT_MODEL
from aml_kg.match import MATCH_PROB

IDENT = re.compile(r"^[\w:.\-]+$")  # 필터 문자열에 끼워 넣는 값은 이 모양만
TIER_MARK = {"green": "🟢", "yellow": "🟡", "red": "🔴", None: "미정"}
WRITE_WORDS = re.compile(
    r"\b(CREATE|MERGE|SET|DELETE|REMOVE|DROP|CALL|LOAD|FOREACH|DETACH|ALTER|GRANT)\b", re.I
)
NEIGHBORS = """MATCH (a:Account {{id: $id}})-[:SENT*0..{k}]-(m:Account)-[s:SENT]-(b:Account)
WITH DISTINCT s, b ORDER BY s.amount_paid DESC LIMIT $limit
RETURN s.tx_id AS tx_id, s.ts AS ts, startNode(s).id AS from_id, endNode(s).id AS to_id,
       s.amount_paid AS amount, s.currency_paid AS currency,
       b.id AS nb, b.bank AS bank, b.owner_kind AS kind, b.pagerank AS pagerank"""
OWNER = """MATCH (c:Customer)-[:OWNS]->(:Account {id: $id})
RETURN c.id AS id, c.name AS name, c.dob AS dob, c.nationality AS nationality, c.kind AS kind"""
STR_DRAFTS = pa.schema(
    [
        pa.field("draft_id", pa.string(), nullable=False),
        pa.field("account", pa.string(), nullable=False),
        pa.field("alert_date", pa.date32(), nullable=False),
        pa.field("body", pa.string(), nullable=False),
        pa.field("cited_ids", pa.list_(pa.string()), nullable=False),
        pa.field("status", pa.string(), nullable=False),  # draft | approved | rejected. 제출 없음
        pa.field("created_at", pa.timestamp("us"), nullable=False),
        pa.field("decided_at", pa.timestamp("us"), nullable=True),  # 승인·반려 시각
    ]
)
DECISIONS = ("approved", "rejected")
# 규칙 Cypher 4개(ADR 0016)가 무엇을 잡는지, 숫자·사실만. 문턱은 detect.rules 상수에서 가져온다.
PATTERN_TEXT = {
    "CYCLE": f"돈이 {rules.CYCLE_HOPS[0]}~{rules.CYCLE_HOPS[1]}단계를 시간순으로 거쳐 "
    f"{rules.CYCLE_DAYS}일 안에 출발 계좌로 돌아옴",
    "FAN_OUT": f"같은 날(UTC) 서로 다른 {rules.K_FAN}개 이상 계좌로 송금",
    "FAN_IN": f"같은 날(UTC) 서로 다른 {rules.K_FAN}개 이상 계좌에서 입금",
    "GATHER_SCATTER": f"{rules.GS_HOURS}시간 안에 {rules.K_GS}개 이상 계좌에서 받아 "
    f"{rules.K_GS}개 이상 계좌로 보냄",
}


def _ident(value: str) -> str:
    if not IDENT.match(value):
        raise ValueError(f"허용하지 않는 값: {value!r}")
    return value


# ── 1. get_alert: 경보 카드 + 그날 특징 ──────────────────────────────────────
def get_alert(account: str, alert_date: date, model: str = DEFAULT_MODEL) -> list[Fact]:
    key = f"account = '{_ident(account)}'"
    rows = lake.read(
        "aml",
        "alerts",
        where=f"model = '{_ident(model)}' AND {key} AND alert_date = '{alert_date}'",
    ).to_pylist()
    if not rows:
        raise LookupError(f"경보 없음: {model} {account} {alert_date}")
    feats = lake.read("aml", TABLE, where=f"{key} AND day = '{alert_date}'").to_pylist()
    return alert_facts(rows[0], feats[0] if feats else None)


def alert_facts(alert: dict, feat: dict | None) -> list[Fact]:
    a, d = alert["account"], alert["alert_date"]
    mark = TIER_MARK.get(alert.get("tier"), alert.get("tier"))
    facts = [
        Fact(
            f"alert:{a}:{d}",
            "alert",
            f"점수 {alert['score']:.3f}, 구간 {mark}, 모델 {alert['model']}",
        )
    ]
    if feat:
        facts.append(Fact(f"feat:{a}:{d}", "features", feature_text(feat)))
    for col in sorted(e.split("#", 1)[1] for e in alert.get("evidence_ids", []) if "#" in e):
        facts.append(Fact(f"feat:{a}:{d}#{col}", "contribution", f"점수에 크게 기여한 열: {col}"))
    return require(facts, "get_alert")


def feature_text(f: dict) -> str:
    return (
        f"보낸 {f['cnt_out_day']}건 {f['sum_out_day']:,.0f}달러, 받은 {f['cnt_in_day']}건 "
        f"{f['sum_in_day']:,.0f}달러, 상대 {f['n_counterparties_day']}계좌, "
        f"달러 외 {f['cnt_non_usd_day']}건, 24시간 {f['cnt_24h']}건 {f['sum_24h']:,.0f}달러"
        f"(기준 금액 바로 아래 {f['cnt_under_threshold_24h']}건), "
        f"2시간 내 내보낸 비율 {f['rapid_out_ratio_2h']:.2f}"
    )


# ── 2. match_patterns: 규칙 Cypher 4개 중 그날 걸린 것 ───────────────────────
def match_patterns(account: str, alert_date: date) -> list[Fact]:
    """aml.alerts의 model="rules" 행을 읽는다(라벨 아님, 규칙 코드가 쓴 것). 없으면 "없음" 사실."""
    key = f"account = '{_ident(account)}' AND alert_date = '{alert_date}'"
    rows = lake.read("aml", "alerts", where=f"model = '{rules.MODEL}' AND {key}").to_pylist()
    return pattern_facts(account, alert_date, rows[0]["evidence_ids"] if rows else [])


def pattern_facts(account: str, alert_date: date, evidence_ids: list[str]) -> list[Fact]:
    names = sorted(e.split(":")[1] for e in evidence_ids if e.startswith("rule:"))
    n_tx = sum(e.startswith("tx:") for e in evidence_ids)
    if not names:
        text = f"규칙 패턴 {len(PATTERN_TEXT)}개({', '.join(PATTERN_TEXT)}) 중 걸린 것 없음"
        return [Fact(f"acct:{account}", "patterns", text)]
    return [
        Fact(
            f"rule:{n}:{account}:{alert_date}",
            "pattern",
            f"규칙 {n}에 걸림: {PATTERN_TEXT.get(n, n)}. 관련 거래 {n_tx}건(규칙 합산)",
        )
        for n in names
    ]


# ── 3. get_neighbors: 거래 상대와 거래 ───────────────────────────────────────
def get_neighbors(driver: Driver, account: str, hops: int = 1, limit: int = 50) -> list[Fact]:
    if hops not in (1, 2):
        raise ValueError("hops는 1 또는 2")
    query = NEIGHBORS.format(k=hops - 1)
    rows, _, _ = driver.execute_query(query, id=account, limit=limit, routing_=RoutingControl.READ)
    return neighbor_facts(account, [r.data() for r in rows])


def neighbor_facts(account: str, rows: list[dict]) -> list[Fact]:
    facts, seen = [], set()
    for r in rows:
        ts = r["ts"].strftime("%m/%d %H:%M") if hasattr(r["ts"], "strftime") else str(r["ts"])[:16]
        text = f"{ts} {r['from_id']}→{r['to_id']} {r['amount']:,.0f} {r['currency']}"
        facts.append(Fact(f"tx:{r['tx_id']}", "transaction", text))
        if r["nb"] not in seen and r["nb"] != account:  # 자기 송금의 자기 자신은 이웃이 아니다
            seen.add(r["nb"])
            pr = f", pagerank {r['pagerank']:.4f}" if r.get("pagerank") is not None else ""
            facts.append(
                Fact(f"acct:{r['nb']}", "account", f"은행 {r['bank']}, 주체 {r['kind']}{pr}")
            )
    if not facts:
        facts.append(Fact(f"acct:{account}", "account", "거래 그래프에 이웃 없음"))
    return facts


# ── 4. check_sanctions: 소유 고객 이름을 제재 명단과 대조(완전 일치 → 없으면 Splink 확률) ──
def check_sanctions(driver: Driver, account: str) -> list[Fact]:
    rows, _, _ = driver.execute_query(OWNER, id=account, routing_=RoutingControl.READ)
    owner = rows[0].data() if rows else None
    if owner is None:
        return [Fact(f"acct:{account}", "sanctions", "KYC 고객 없음(시스템 계좌), 대조 생략")]
    names = ", ".join(f"'{n}'" for n in name_variants(owner["name"]))
    hits = lake.read("aml", "sanction_names", where=f"name IN ({names})").to_pylist()
    ids = ", ".join(f"'{_ident(h['entity_id'])}'" for h in hits)
    entities = (
        lake.read("aml", "sanctions", where=f"entity_id IN ({ids})").to_pylist() if hits else []
    )
    if hits:
        return sanction_facts(account, owner, hits, entities)
    return probable_facts(account, owner, probable_matches(owner["id"]))


def probable_matches(customer_id: str) -> list[dict]:
    """aml.name_matches(ADR 0019)에서 이 고객의 확률 ≥ MATCH_PROB 행. 표가 아직 없으면 빈 목록."""
    try:
        rows = lake.read("aml", "name_matches", where=f"customer_id = '{_ident(customer_id)}'")
    except NoSuchTableError:
        return []
    return [r for r in rows.to_pylist() if r["probability"] >= MATCH_PROB]


def name_variants(name: str) -> list[str]:
    base = " ".join(name.replace("'", "").split())
    return sorted({base, base.upper(), base.title()})


def probable_facts(account: str, owner: dict, matches: list[dict]) -> list[Fact]:
    """완전 일치가 없을 때. 매치마다 확률과 항목별 가중치 설명(숫자·사실만, 판단 없음)."""
    if not matches:
        text = f"고객 '{owner['name']}'({owner['kind']}) 제재 명단 완전 일치 없음, 확률 매치 없음"
        return [Fact(f"acct:{account}", "sanctions", text)]
    return [
        Fact(
            f"sanction:{m['sanction_id']}",
            "sanction_match",
            f"명단 이름 '{m['sanction_name']}' 고객 '{m['customer_name']}' "
            f"확률 {m['probability']:.2f}: {m['explanation']}",
        )
        for m in sorted(matches, key=lambda m: -m["probability"])
    ]


def sanction_facts(account: str, owner: dict, hits: list[dict], entities: list[dict]) -> list[Fact]:
    """완전 일치가 있을 때. 생년·국적 일치 여부를 같이 적어 동명이인을 단정하지 않게 한다."""
    name = owner["name"]
    by_id = {e["entity_id"]: e for e in entities}
    facts = []
    for h in hits:
        e = by_id.get(h["entity_id"], {})
        dob = str(owner.get("dob") or "")
        birth = e.get("birth_date") or ""
        same_dob = "일치" if birth and dob.startswith(birth[:4]) else "불일치·미상"
        same_nat = "일치" if e.get("nationality") == owner.get("nationality") else "불일치·미상"
        text = (
            f"명단 이름 '{h['name']}'({h['kind']}, {e.get('schema', '?')}) "
            f"고객 '{name}'와 완전 일치, 생년 {same_dob}, 국적 {same_nat}"
        )
        facts.append(Fact(f"sanction:{h['entity_id']}", "sanction_match", text))
    return facts


# ── 5. run_cypher_readonly: 읽기 전용 열람 창구 ────────────────────────────
def guard_readonly(cypher: str) -> str:
    q = cypher.strip().rstrip(";")
    if not q.upper().startswith("MATCH"):
        raise ValueError("Cypher는 MATCH로 시작해야 한다")
    if WRITE_WORDS.search(q):
        raise ValueError(f"쓰기 단어 금지: {WRITE_WORDS.search(q).group(0)}")
    return q


def run_cypher_readonly(driver: Driver, cypher: str, limit: int = 200) -> list[Fact]:
    q = guard_readonly(cypher)
    rows, _, _ = driver.execute_query(
        f"{q} LIMIT {min(int(limit), 200)}", routing_=RoutingControl.READ
    )
    return cypher_facts(q, [r.data() for r in rows])


def cypher_facts(cypher: str, rows: list[dict]) -> list[Fact]:
    key = hashlib.sha1(cypher.encode()).hexdigest()[:8]
    if not rows:
        return [Fact(f"cypher:{key}:0", "cypher", "결과 0행")]
    dump = [json.dumps(r, ensure_ascii=False, default=str)[:200] for r in rows]
    return [Fact(f"cypher:{key}:{i}", "cypher", d) for i, d in enumerate(dump, 1)]


# ── 6. save_str_draft: 인용 검사 뒤 status=draft 저장. 제출 없음 ──────────────
def save_str_draft(account: str, alert_date: date, body: str, cited_ids: list[str]) -> Fact:
    table = draft_table(account, alert_date, body, cited_ids)
    draft_id = table["draft_id"][0].as_py()
    _upsert(table, draft_id)
    text = f"초안 저장(status=draft), {len(sentences(body))}문장, 인용 {len(set(cited_ids))}개"
    return Fact(f"str:{draft_id}", "str_draft", text)


def draft_table(account: str, alert_date: date, body: str, cited_ids: list[str]) -> pa.Table:
    """인용 검사를 통과한 본문만 표로. 실패하면 어느 문장이 문제인지 담아 예외."""
    problems = review(body, set(cited_ids))
    if problems:
        raise ValueError("초안 거부: " + " / ".join(problems))
    draft_id = "D-" + hashlib.sha1(f"{account}|{alert_date}|{body}".encode()).hexdigest()[:8]
    return pa.table(
        {
            "draft_id": [draft_id], "account": [account], "alert_date": [alert_date],
            "body": [body], "cited_ids": [sorted(set(cited_ids))], "status": ["draft"],
            "created_at": [_now()], "decided_at": [None],
        },
        schema=STR_DRAFTS,
    )  # fmt: skip


def _upsert(table: pa.Table, draft_id: str) -> None:
    """같은 draft_id 행을 지우고 넣는다. 새 초안은 지울 행이 없어 pyiceberg가 경고하므로 숨긴다."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Delete operation did not match any records")
        lake.overwrite(lake.catalog(), "aml", "str_drafts", table, where=f"draft_id = '{draft_id}'")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ── 7. decide_str_draft: 사람이 승인·반려. 제출 아님 ──────────────────────────
def decide_str_draft(draft_id: str, status: str) -> Fact:
    if status not in DECISIONS:
        raise ValueError(f"status는 {DECISIONS} 중 하나")
    rows = lake.read("aml", "str_drafts", where=f"draft_id = '{_ident(draft_id)}'").to_pylist()
    if not rows:
        raise LookupError(f"초안 없음: {draft_id}")
    row = {**rows[0], "status": status, "decided_at": _now()}
    _upsert(pa.Table.from_pylist([row], schema=STR_DRAFTS), draft_id)
    return Fact(f"str:{draft_id}", "str_draft", f"status={status}")
