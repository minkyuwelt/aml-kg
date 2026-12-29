# 규칙 문턱 집계: 학습 기간 세탁 사건에서 세기
2026-12-29 · 맥 M6 32GB · main `51d59fe`

ADR 0016의 문턱(K_FAN 8, K_GS 4, 48시간, 3~6단계, 7일)은 세지 않고 정한 값이었다. 학습 기간(09-08 이전,
`ts_end`가 경계 앞인 사건)의 세탁 사건만으로 세어 본다. 평가 기간은 읽지 않는다. 읽기 전용이고 저장하는 것이 없다.

## 명령
`uv run --extra match python /tmp/rule_counts.py` (스크립트는 맨 아래)

## 출력 (핵심만)
"잡힘"은 그 유형의 규칙 하나가 사건의 중심 계좌·날짜에 걸리는지만 본다. `eval-hit`의 적중(네 규칙 중 무엇이든
사건 거래에 닿으면 적중)보다 엄격하므로 `2026-12-22-rules-mac.md`의 적중률과 바로 비교하지 않는다.
"경보"는 학습 기간 전체에서 그 문턱에 걸리는 (계좌, 날짜) 수다.

학습 기간 사건: BIPARTITE 28 · CYCLE 24 · FAN-IN 16 · FAN-OUT 24 · GATHER-SCATTER 11 · RANDOM 20 · SCATTER-GATHER 15 · STACK 16.

| 문턱 k | FAN-OUT 잡힘/24 | 경보 | FAN-IN 잡힘/16 | 경보 |
|---|---|---|---|---|
| 2 | 18 | 295,488 | 15 | 351,612 |
| 3 | 12 | 135,685 | 12 | 42,196 |
| 4 | 9 | 68,048 | 9 | 9,582 |
| 5 | 4 | 36,048 | 5 | 4,630 |
| 6 | 2 | 19,257 | 3 | 3,243 |
| 7 | 2 | 10,715 | 2 | 2,542 |
| **8 (지금)** | 1 | 6,146 | 1 | 2,181 |
| 10 | 1 | 2,076 | 0 | 1,753 |
| 12 | 1 | 811 | 0 | 1,449 |

사건별 하루 최대 상대 수(최소 / 중앙 / 최대): FAN-OUT 1 / 2.5 / 14, FAN-IN 1 / 4 / 9.

GATHER-SCATTER (사건 11, 잡힘 / 경보):

| 문턱 k | 24시간 | 48시간(지금) | 96시간 |
|---|---|---|---|
| 2 | 6 / 54,122 | 7 / 65,806 | 7 / 77,845 |
| 3 | 2 / 2,334 | 4 / 3,118 | 5 / 4,187 |
| **4 (지금)** | 1 / 159 | 1 / 231 | 2 / 337 |
| 5 | 0 / 33 | 0 / 44 | 0 / 57 |

CYCLE (사건 24, 고리가 안 닫힌 사건 0):

| 단계 | 2 | 3 | 4 | 5 | 6 | 7 | 10 |
|---|---|---|---|---|---|---|---|
| 사건 | 10 | 5 | 2 | 1 | 1 | 2 | 3 |

첫~끝 거래 기간: 1일 이내 4 · 1~3일 10 · 3~7일 10 · 7일 초과 0 (최대 4.0일). 지금 규칙(3~6단계, 7일) 안: 9 / 24.

## 판정
통과 기준은 없다(문턱을 고르는 실행이 아니라 세는 실행). 읽은 것:
- **FAN·GATHER-SCATTER 문턱은 그대로 둔다.** 세탁 사건의 하루 상대 수가 정상 계좌와 겹친다(FAN-OUT 중앙 2.5).
  K_FAN을 4로 낮추면 FAN-OUT은 8건을 더 잡고 경보가 11배(6,146 → 68,048), FAN-IN은 8건에 4.4배다. 평가 기간
  규칙 경보는 이미 3,720건으로 예산 4,300에 가깝고(`2026-12-22-rules-mac.md`), 규칙 점수는 순위를 못 가른다.
- **CYCLE_DAYS 7은 넉넉하다**(전부 4일 안). **CYCLE_HOPS 3~6은 24건 중 9건만 덮는다.** 2단계(A→B→A) 10건은
  서로 주고받는 정상 거래와 모양이 같아 경보 수를 세지 않고는 넣을 수 없고, 7~10단계는 지금도 998초인 탐색이 더 길어진다.

## 메모
- 문턱을 낮출 수 있는 자리는 경보 생성이 아니라 "이미 모델이 경보를 낸 계좌에 사실 붙이기"(`match_patterns`, ADR 0014)다.
  거기서는 경보 수가 늘지 않는다. 그 도구를 만들 때 위 중앙값(송금 2.5, 수신 4)을 참고한다.
- 2단계 순환의 경보 수는 아직 세지 않았다.
- 사건 수가 11~24건이라 문턱 한 칸 차이는 우연일 수 있다. 위 결론은 "11배" 같은 큰 차이에만 기댄다.

<details><summary>스크립트</summary>

```python
"""학습 기간(09-08 이전) 세탁 사건에서 규칙 문턱 후보를 센다. 읽기 전용, 평가 기간은 보지 않는다."""
import duckdb
from aml_kg import lake
from aml_kg.eval.split import EVAL_START

tx = lake.read("aml", "transactions", ("tx_id", "ts", "from_bank", "from_account", "to_bank", "to_account"))
labels = lake.read("eval", "tx_labels")
patterns = lake.read("eval", "patterns")
con = duckdb.connect()
con.execute(f"SET TimeZone='UTC'; CREATE MACRO cutoff() AS TIMESTAMP '{EVAL_START:%Y-%m-%d %H:%M:%S}'")
con.execute("""CREATE TABLE t AS SELECT tx_id, ts, CAST(ts AS DATE) AS day,
  ltrim(from_bank,'0')||':'||from_account AS a, ltrim(to_bank,'0')||':'||to_account AS b
  FROM tx WHERE ts < cutoff() AND NOT (from_bank = to_bank AND from_account = to_account)""")
con.execute("""CREATE TABLE ev AS SELECT p.pattern_id AS e, p.pattern_type AS typ, t.* FROM patterns p
  JOIN labels l ON l.pattern_id = p.pattern_id AND l.is_laundering JOIN t USING (tx_id)
  WHERE p.ts_end < cutoff()""")
con.execute("CREATE TABLE outd AS SELECT a AS acct, day, count(DISTINCT b) AS n FROM t GROUP BY 1,2")
con.execute("CREATE TABLE ind AS SELECT b AS acct, day, count(DISTINCT a) AS n FROM t GROUP BY 1,2")

def show(title, sql):
    print(f"\n## {title}")
    cur = con.execute(sql)
    print(" | ".join(d[0] for d in cur.description))
    for row in cur.fetchall():
        print(" | ".join(str(v) for v in row))

show("학습 기간 사건 수", "SELECT typ, count(DISTINCT e) AS 사건, count(*) AS 거래 FROM ev GROUP BY 1 ORDER BY 1")
KS = "(SELECT unnest(range(2, 13)) AS k)"
for typ, deg, side in (("FAN-OUT", "outd", "a"), ("FAN-IN", "ind", "b")):
    con.execute(f"""CREATE OR REPLACE TABLE best AS SELECT e, max(d.n) AS n FROM ev
      JOIN {deg} d ON d.acct = ev.{side} AND d.day = ev.day WHERE typ = '{typ}' GROUP BY 1""")
    show(f"{typ}: 문턱 k별 (학습 사건 중 잡힘 / 학습 기간 경보 수)", f"""SELECT k,
      (SELECT count(*) FROM best WHERE n >= k) AS 잡힘, (SELECT count(*) FROM best) AS 사건,
      (SELECT count(*) FROM {deg} WHERE n >= k) AS 경보 FROM {KS} ORDER BY k""")
    show(f"{typ}: 사건별 하루 최대 상대 수 분포", "SELECT min(n) AS 최소, median(n) AS 중앙, max(n) AS 최대 FROM best")

for hours in (24, 48, 96):
    con.execute(f"""CREATE OR REPLACE TABLE gs AS
      WITH i AS (SELECT b AS acct, day, count(DISTINCT a) AS n_in, max(ts) AS last_in FROM t GROUP BY 1,2 HAVING count(DISTINCT a) >= 2)
      SELECT i.acct, i.day, i.n_in, count(DISTINCT o.b) AS n_out FROM i JOIN t o
        ON o.a = i.acct AND o.ts > i.last_in AND o.ts <= i.last_in + INTERVAL {hours} HOUR GROUP BY 1,2,3""")
    con.execute("""CREATE OR REPLACE TABLE best AS SELECT ev.e, max(coalesce(least(g.n_in, g.n_out), 0)) AS n FROM ev
      LEFT JOIN gs g ON g.acct = ev.b AND g.day = ev.day WHERE typ = 'GATHER-SCATTER' GROUP BY 1""")
    show(f"GATHER-SCATTER {hours}시간: 문턱 k별 (잡힘 / 사건 / 경보)", f"""SELECT k,
      (SELECT count(*) FROM best WHERE n >= k) AS 잡힘, (SELECT count(*) FROM best) AS 사건,
      (SELECT count(*) FROM gs WHERE least(n_in, n_out) >= k) AS 경보 FROM {KS} WHERE k <= 8 ORDER BY k""")

con.execute("""CREATE OR REPLACE TABLE cyc AS SELECT e, count(*) AS hops, date_diff('hour', min(ts), max(ts)) / 24.0 AS days,
  count(DISTINCT a) AS senders, bool_and(a_ok) AS closed FROM (
    SELECT ev.*, b IN (SELECT a FROM ev x WHERE x.e = ev.e) AS a_ok FROM ev WHERE typ = 'CYCLE') GROUP BY 1""")
show("CYCLE: 단계 수 분포(사건 수)", "SELECT hops AS 단계, count(*) AS 사건 FROM cyc GROUP BY 1 ORDER BY 1")
show("CYCLE: 첫~끝 거래 기간(일) 분포", """SELECT count(*) FILTER (days <= 1) AS "1일 이내", count(*) FILTER (days > 1 AND days <= 3) AS "3일",
  count(*) FILTER (days > 3 AND days <= 7) AS "7일", count(*) FILTER (days > 7 AND days <= 14) AS "14일",
  count(*) FILTER (days > 14) AS "14일 초과", round(max(days), 1) AS 최대 FROM cyc""")
show("CYCLE: 지금 규칙(3~6단계, 7일) 안에 드는 사건", """SELECT count(*) FILTER (hops BETWEEN 3 AND 6 AND days <= 7) AS 안,
  count(*) AS 전체, count(*) FILTER (NOT closed) AS "고리가 안 닫힘" FROM cyc""")
```
</details>
