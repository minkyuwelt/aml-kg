-- Flink 잡: tx.raw(Kafka)를 읽어 계좌별 시간 창 특징을 acct.features(Kafka, 키 = account)로 내보낸다.
-- 거래 한 건 = 보낸 계좌·받은 계좌 각 한 줄. 열 정의는 docs/architecture.md 5.1 acct.features.
-- 창은 이벤트 시간(ts) 기준 OVER 창: 행마다 "내 앞 24시간(2시간)"을 집계한다. 세탁 라벨은 없다.

-- 워터마크 = 지금까지 본 가장 늦은 ts - 1시간. 그보다 옛 거래가 뒤늦게 오면 창 계산에서 빠진다
-- (Flink 지표 numLateRecordsDropped). 워터마크는 파티션 4개 중 가장 느린 것을 따르고, 창 결과는 워터마크가
-- 그 행의 ts를 지나야 나온다. 그래서 마지막 거래들의 결과는 모든 파티션에 더 늦은 거래가 와야 나온다
-- (scripts/features_smoke.py가 마감 거래를 파티션마다 보내는 이유). 02 잡과 다른 그룹(flink-features).
-- 상태(24시간 창, HashMap 백엔드)는 체크포인트마다 전체가 창고에 쓰인다(수십~수백 MB). 공통 10초면 초당 15MB라
-- SeaweedFS가 버티지 못해 60초로 늦춘다. Kafka 싱크는 바로 쓰므로 acct.features 지연에는 영향 없다.
SET 'execution.checkpointing.interval' = '60s';

CREATE TABLE tx_raw (
  tx_id             BIGINT,
  ts                TIMESTAMP(3),
  from_bank         STRING,
  from_account      STRING,
  to_bank           STRING,
  to_account        STRING,
  amount_paid       DECIMAL(18, 2),
  currency_paid     STRING,
  amount_received   DECIMAL(18, 2),
  currency_received STRING,
  channel           STRING,
  WATERMARK FOR ts AS ts - INTERVAL '1' HOUR
) WITH (
  'connector' = 'kafka',
  'topic' = 'tx.raw',
  'properties.bootstrap.servers' = 'kafka:9092',
  'properties.group.id' = 'flink-features',
  'scan.startup.mode' = 'group-offsets',
  'properties.auto.offset.reset' = 'earliest',
  'format' = 'json',
  'json.timestamp-format.standard' = 'ISO-8601',
  'json.ignore-parse-errors' = 'true'
);

CREATE TABLE acct_features (
  account                 STRING,
  window_end              TIMESTAMP(3),
  cnt_24h                 BIGINT,
  sum_24h                 DECIMAL(18, 2),
  cnt_under_threshold_24h BIGINT,
  rapid_out_ratio_2h      DOUBLE
) WITH (
  'connector' = 'kafka',
  'topic' = 'acct.features',
  'properties.bootstrap.servers' = 'kafka:9092',
  'key.format' = 'raw',
  'key.fields' = 'account',
  'value.format' = 'json',
  'value.json.timestamp-format.standard' = 'ISO-8601'
);

-- 거래 한 건을 계좌 기준 두 줄로 편다. 건수는 전 통화를 세고, 금액은 달러만 더한다(ADR 0010).
-- 달러 외 거래의 금액은 0으로 두어 통화를 섞지 않는다.
CREATE TEMPORARY VIEW legs AS
SELECT from_account AS account, ts, 1 AS is_out,
  CASE WHEN currency_paid = 'US Dollar' THEN amount_paid ELSE CAST(0 AS DECIMAL(18, 2)) END AS amt_out,
  CAST(0 AS DECIMAL(18, 2)) AS amt_in
FROM tx_raw WHERE tx_id IS NOT NULL
UNION ALL
SELECT to_account, ts, 0, CAST(0 AS DECIMAL(18, 2)),
  CASE WHEN currency_received = 'US Dollar' THEN amount_received ELSE CAST(0 AS DECIMAL(18, 2)) END
FROM tx_raw WHERE tx_id IS NOT NULL;

-- Flink는 SELECT 하나에 창 하나만 허용해 2시간 창을 먼저, 24시간 창을 바깥에서 센다.
CREATE TEMPORARY VIEW with_2h AS
SELECT account, ts, is_out, amt_out,
  SUM(amt_out) OVER w AS out_2h,
  SUM(amt_in)  OVER w AS in_2h
FROM legs
WINDOW w AS (PARTITION BY account ORDER BY ts RANGE BETWEEN INTERVAL '2' HOUR PRECEDING AND CURRENT ROW);

INSERT INTO acct_features
SELECT account, ts AS window_end,
  SUM(is_out) OVER w AS cnt_24h,
  CAST(SUM(amt_out) OVER w AS DECIMAL(18, 2)) AS sum_24h,
  SUM(CASE WHEN amt_out >= 9000 AND amt_out < 10000 THEN 1 ELSE 0 END) OVER w AS cnt_under_threshold_24h,
  CASE WHEN out_2h + in_2h > 0 THEN CAST(out_2h / (out_2h + in_2h) AS DOUBLE) ELSE 0.0 END AS rapid_out_ratio_2h
FROM with_2h
WINDOW w AS (PARTITION BY account ORDER BY ts RANGE BETWEEN INTERVAL '24' HOUR PRECEDING AND CURRENT ROW);
