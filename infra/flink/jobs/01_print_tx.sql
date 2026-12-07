-- 첫 Flink 잡: tx.raw를 읽어 TaskManager 로그에 찍는다 (Kafka → Flink 연결 확인용).
-- 열 이름은 docs/architecture.md 5.1 메시지 계약과 같다.

CREATE TABLE tx_raw (
  tx_id    STRING,
  ts       TIMESTAMP(3),
  `from`   STRING,
  `to`     STRING,
  amount   DOUBLE,
  currency STRING
) WITH (
  'connector' = 'kafka',
  'topic' = 'tx.raw',
  'properties.bootstrap.servers' = 'kafka:9092',
  'properties.group.id' = 'flink-print',
  'scan.startup.mode' = 'earliest-offset',
  'format' = 'json',
  'json.timestamp-format.standard' = 'ISO-8601'
);

-- print 커넥터: 결과를 TaskManager stdout에 찍는 가짜 싱크. 다음 단계에서 Iceberg로 바뀐다.
CREATE TABLE tx_print WITH ('connector' = 'print') LIKE tx_raw (EXCLUDING OPTIONS);

INSERT INTO tx_print SELECT * FROM tx_raw;
