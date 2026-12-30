-- 되돌아온 돈(ADR 0025). A→B로 보낸 돈이 72시간 안에 B→A로 돌아오면, 돌아온 날의 두 계좌에
-- 걸린 시간(시간 단위, 그날 가장 짧은 것). 자기 계좌 이체는 뺀다. 통화·금액은 보지 않는다.
-- 왕복이 있는 (계좌, 날짜)만 나온다. {tx}·{where}는 day_features.sql과 같다.
WITH edges AS (
  SELECT a, b, ts FROM (
    SELECT concat(ltrim(from_bank, '0'), ':', from_account) AS a,
           concat(ltrim(to_bank, '0'), ':', to_account) AS b, ts
    FROM {tx} WHERE {where}
  ) WHERE a <> b
),
back AS (
  SELECT r.a AS returner, r.b AS origin, date(r.ts) AS day,
    min(date_diff('second', s.ts, r.ts)) / 3600.0 AS gap_h
  FROM edges r JOIN edges s ON s.a = r.b AND s.b = r.a
    AND s.ts < r.ts AND s.ts >= r.ts - INTERVAL '72' HOUR
  GROUP BY 1, 2, 3
)
SELECT account, day, min(gap_h) AS gap_h FROM (
  SELECT returner AS account, day, gap_h FROM back UNION ALL SELECT origin, day, gap_h FROM back
) GROUP BY 1, 2
