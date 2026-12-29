-- (계좌, 날짜) 특징 표. 거래 한 건을 보낸 계좌·받은 계좌 두 줄로 펴고(legs), 3단계 Flink 03 잡과 같은 규칙:
-- 건수는 전 통화, 금액은 달러만(ADR 0010). 계좌 id = ltrim(은행 코드, '0') || ':' || 계좌 번호 (architecture 5.2).
-- 창 4열(cnt_24h, sum_24h, cnt_under_threshold_24h, rapid_out_ratio_2h)은 03_features.sql과 정의가 같고,
-- 하루에 거래가 여럿이면 그날 마지막 거래 시점 값(rn = 1)을 쓴다. {where}는 전체면 true, 표본이면 날짜 조건,
-- {tx}는 거래 표 이름(테스트는 작은 표를 넣는다).
-- roundtrip_gap_h(ADR 0025): A→B로 보낸 돈이 72시간 안에 B→A로 돌아오면, 돌아온 날의 두 계좌 행에
-- 걸린 시간(시간 단위, 그날 가장 짧은 것). 없으면 -1. 자기 계좌 이체는 뺀다. 통화·금액은 보지 않는다.
WITH legs AS (
  SELECT concat(ltrim(from_bank, '0'), ':', from_account) AS account, ts,
         concat(ltrim(to_bank, '0'), ':', to_account) AS counterparty, 1 AS is_out,
         CASE WHEN currency_paid = 'US Dollar' THEN amount_paid ELSE CAST(0 AS DECIMAL(18, 2)) END AS amt_out,
         CAST(0 AS DECIMAL(18, 2)) AS amt_in,
         CASE WHEN currency_paid = 'US Dollar' THEN 0 ELSE 1 END AS non_usd
  FROM {tx} WHERE {where}
  UNION ALL
  SELECT concat(ltrim(to_bank, '0'), ':', to_account), ts,
         concat(ltrim(from_bank, '0'), ':', from_account), 0,
         CAST(0 AS DECIMAL(18, 2)),
         CASE WHEN currency_received = 'US Dollar' THEN amount_received ELSE CAST(0 AS DECIMAL(18, 2)) END,
         CASE WHEN currency_received = 'US Dollar' THEN 0 ELSE 1 END
  FROM {tx} WHERE {where}
),
win AS (
  SELECT account, ts,
    SUM(is_out) OVER w24 AS cnt_24h,
    SUM(amt_out) OVER w24 AS sum_24h,
    SUM(CASE WHEN amt_out >= 9000 AND amt_out < 10000 THEN 1 ELSE 0 END) OVER w24 AS cnt_under_threshold_24h,
    SUM(amt_out) OVER w2 AS out_2h,
    SUM(amt_in) OVER w2 AS in_2h,
    row_number() OVER (PARTITION BY account, date(ts) ORDER BY ts DESC) AS rn
  FROM legs
  WINDOW w24 AS (PARTITION BY account ORDER BY ts RANGE BETWEEN INTERVAL '24' HOUR PRECEDING AND CURRENT ROW),
         w2  AS (PARTITION BY account ORDER BY ts RANGE BETWEEN INTERVAL '2' HOUR PRECEDING AND CURRENT ROW)
),
day AS (
  SELECT account, date(ts) AS day,
    SUM(is_out) AS cnt_out_day, SUM(amt_out) AS sum_out_day,
    SUM(1 - is_out) AS cnt_in_day, SUM(amt_in) AS sum_in_day,
    count(DISTINCT counterparty) AS n_counterparties_day, SUM(non_usd) AS cnt_non_usd_day
  FROM legs GROUP BY 1, 2
),
back AS (
  SELECT r.account AS returner, r.counterparty AS origin, date(r.ts) AS day,
    min(date_diff('second', s.ts, r.ts)) / 3600.0 AS gap_h
  FROM legs r JOIN legs s ON s.account = r.counterparty AND s.counterparty = r.account
    AND s.ts < r.ts AND s.ts >= r.ts - INTERVAL '72' HOUR
  WHERE r.is_out = 1 AND s.is_out = 1 AND r.account <> r.counterparty
  GROUP BY 1, 2, 3
),
roundtrip AS (
  SELECT account, day, min(gap_h) AS gap_h FROM (
    SELECT returner AS account, day, gap_h FROM back UNION ALL SELECT origin, day, gap_h FROM back
  ) GROUP BY 1, 2
)
SELECT d.account, d.day, d.cnt_out_day, d.sum_out_day, d.cnt_in_day, d.sum_in_day, d.n_counterparties_day,
  d.cnt_non_usd_day,
  w.cnt_24h, w.sum_24h, w.cnt_under_threshold_24h,
  CASE WHEN w.out_2h + w.in_2h > 0 THEN CAST(w.out_2h / (w.out_2h + w.in_2h) AS DOUBLE) ELSE 0.0 END
    AS rapid_out_ratio_2h,
  COALESCE(CAST(rt.gap_h AS DOUBLE), -1.0) AS roundtrip_gap_h
FROM day d JOIN win w ON w.account = d.account AND date(w.ts) = d.day AND w.rn = 1
LEFT JOIN roundtrip rt ON rt.account = d.account AND rt.day = d.day
