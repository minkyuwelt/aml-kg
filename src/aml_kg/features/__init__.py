"""특징 표(7단계 입력). (계좌, 날짜) 한 행 = 그날 요약 6열 + 24시간·2시간 창 4열(architecture 5.2)
+ 되돌아온 돈 1열(ADR 0025). 건수는 전 통화(ADR 0010), 금액은 달러로 환산(ADR 0026·0028).

계산은 Trino가 하고 결과도 Trino가 Iceberg `aml.account_day_features`에 바로 쓴다(CREATE TABLE AS).
정답(세탁 라벨)은 이 표에 없다. 학습 코드가 eval.tx_labels에서 따로 붙인다(safety 규칙).
"""

from datetime import date, timedelta
from pathlib import Path

import trino

from aml_kg.settings import settings

TABLE = "account_day_features"
SQL = (Path(__file__).parent / "day_features.sql").read_text()
ROUNDTRIP_SQL = (Path(__file__).parent / "roundtrip.sql").read_text()
COLUMNS = (
    "account", "day", "cnt_out_day", "sum_out_day", "cnt_in_day", "sum_in_day",
    "n_counterparties_day", "cnt_non_usd_day",
    "cnt_24h", "sum_24h", "cnt_under_threshold_24h", "rapid_out_ratio_2h", "roundtrip_gap_h",
)  # fmt: skip

# 1 외화 = 몇 달러. 데이터의 환전 거래에서 센 값(달러가 낀 환전의 중앙값). 환전 72,133건의 99.93%가
# 0.1% 안에서 맞는다(docs/runs/2026-12-30-fx-rates-mac.md). 실제 2022-09 환율과 다르다.
# 비트코인: 원본 CSV(소수 6자리)의 0.1개 이상 환전 19건이 모두 0.1% 안(ADR 0028,
# docs/runs/2026-12-30-btc-rate-mac.md). 거래 표 금액이 소수 2자리라 한 건에 최대 59달러 어긋난다
RATES = {
    "US Dollar": "1", "Euro": "1.17178", "Yuan": "0.149307", "UK Pound": "1.29166",
    "Swiss Franc": "1.0929", "Rupee": "0.0136158", "Yen": "0.00948767", "Ruble": "0.0128528",
    "Shekel": "0.296121", "Canadian Dollar": "0.757978", "Australian Dollar": "0.707814",
    "Mexican Peso": "0.0472968", "Saudi Riyal": "0.266588", "Brazil Real": "0.177101",
    "Bitcoin": "11881.95",
}  # fmt: skip


def usd(amount: str, currency: str) -> str:
    """금액 열을 달러로 바꾸는 SQL 식. 환율표에 없는 통화는 0."""
    whens = " ".join(f"WHEN '{c}' THEN {r}" for c, r in RATES.items())
    return f"CAST({amount} * CASE {currency} {whens} ELSE 0 END AS DECIMAL(18, 2))"


def connect() -> trino.dbapi.Connection:
    """Trino 접속. 안 떠 있으면 traceback 대신 한 줄로 끝낸다(query 프로필)."""
    conn = trino.dbapi.connect(
        host=settings.trino_host, port=settings.trino_port, user="aml", catalog="lakekeeper",
        schema="aml",
    )  # fmt: skip
    try:
        query(conn, "SELECT 1")
    except trino.exceptions.TrinoConnectionError:
        raise SystemExit(
            f"Trino 접속 실패({settings.trino_host}:{settings.trino_port}). "
            "`make up P=query` 뒤 다시 실행"
        ) from None
    except trino.exceptions.TrinoQueryError as e:
        if e.error_name != "SERVER_STARTING_UP":
            raise
        raise SystemExit("Trino가 아직 켜지는 중. 20초 뒤 다시 실행") from None
    return conn


def query(conn, sql: str) -> list[tuple]:
    cur = conn.cursor()
    cur.execute(sql)
    return cur.fetchall()


def where(first_day: date | None, days: int) -> str:
    """표본은 첫 날짜부터 days일만. 전체는 true."""
    if first_day is None:
        return "true"
    end = first_day + timedelta(days=days)
    return f"ts < TIMESTAMP '{end} 00:00:00'"


def check(conn) -> dict:
    """거래 표 행 수·날짜 범위, 금액 열에 드는 거래 비율, 기존 특징 표 행 수. 쓰지 않는다."""
    known = ", ".join(f"'{c}'" for c in RATES)
    n, lo, hi, seen = query(
        conn,
        "SELECT count(*), min(date(ts)), max(date(ts)),"
        f" sum(CASE WHEN currency_paid IN ({known}) THEN 1 ELSE 0 END) FROM transactions",
    )[0]
    existing = query(conn, f"SELECT count(*) FROM {TABLE}")[0][0] if exists(conn) else 0
    return {
        "transactions": n, "날짜": f"{lo} ~ {hi}",
        "환율표에 있는 통화(보낸 쪽, 금액 열에 듦)": f"{seen:,} ({seen / n:.0%})",
        f"기존 {TABLE}": existing,
    }  # fmt: skip


def exists(conn) -> bool:
    return any(r[0] == TABLE for r in query(conn, "SHOW TABLES"))


def build(conn, first_day: date | None = None, days: int = 1, tx: str = "transactions",
          table: str = TABLE) -> int:  # fmt: skip
    """표를 지우고 다시 만든다(멱등). 쓴 행 수를 돌려준다.

    되돌아온 돈은 따로 계산해 작은 임시 표에 두고 붙인다(한 문장이면 메모리 한도 초과, ADR 0025).
    """
    w, rt = where(first_day, days), f"{table}_roundtrip"
    query(conn, f"DROP TABLE IF EXISTS {rt}")
    query(conn, f"CREATE TABLE {rt} AS {ROUNDTRIP_SQL.replace('{where}', w).replace('{tx}', tx)}")
    try:
        query(conn, f"DROP TABLE IF EXISTS {table}")
        sql = SQL.replace("{where}", w).replace("{tx}", tx).replace("{roundtrip}", rt)
        sql = sql.replace("{usd_paid}", usd("amount_paid", "currency_paid"))
        sql = sql.replace("{usd_received}", usd("amount_received", "currency_received"))
        with_part = "WITH (partitioning = ARRAY['day'])"
        return query(conn, f"CREATE TABLE {table} {with_part} AS {sql}")[0][0]
    finally:
        query(conn, f"DROP TABLE IF EXISTS {rt}")


def expected(conn, first_day: date | None = None, days: int = 1) -> int:
    """기대 행 수 = 거래가 있는 고유 (계좌, 날짜) 수(전 통화)."""
    w = where(first_day, days)
    sql = f"""SELECT count(*) FROM (
      SELECT concat(ltrim(from_bank, '0'), ':', from_account) a, date(ts) d
        FROM transactions WHERE {w}
      UNION SELECT concat(ltrim(to_bank, '0'), ':', to_account), date(ts)
        FROM transactions WHERE {w})"""
    return query(conn, sql)[0][0]


def summary(conn) -> dict:
    """끝 검증 재료: 행 수, null 있는 행, 비율 열 범위, 되돌아온 돈이 있는 행 수."""
    nulls = " OR ".join(f"{c} IS NULL" for c in COLUMNS)
    rows, bad, lo, hi, back = query(
        conn,
        f"SELECT count(*), sum(CASE WHEN {nulls} THEN 1 ELSE 0 END),"
        " min(rapid_out_ratio_2h), max(rapid_out_ratio_2h),"
        f" sum(CASE WHEN roundtrip_gap_h >= 0 THEN 1 ELSE 0 END) FROM {TABLE}",
    )[0]
    return {"rows": rows, "null_rows": bad, "ratio_min": lo, "ratio_max": hi, "roundtrip": back}


def passed(s: dict, want: int) -> bool:
    return (
        s["rows"] == want > 0 and s["null_rows"] == 0 and 0 <= s["ratio_min"] <= s["ratio_max"] <= 1
    )
