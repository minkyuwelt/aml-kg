-- Flink 잡: tx.raw(Kafka)를 읽어 Iceberg 테이블 aml.transactions(SeaweedFS)에 쓴다.
-- 커밋은 체크포인트 때만 일어난다 (flink/common.yaml, 10초). 그 사이 데이터는 Trino에 안 보인다.
-- 열은 docs/architecture.md 5.1 tx.raw 계약(11필드, ADR 0006)과 같다. 세탁 라벨은 없다.

-- Lakekeeper REST 카탈로그. S3 자격증명은 Lakekeeper가 테이블마다 단기 발급(STS)한다.
CREATE CATALOG lakekeeper WITH (
  'type' = 'iceberg',
  'catalog-type' = 'rest',
  'uri' = 'http://lakekeeper:8181/catalog',
  'warehouse' = 'warehouse',
  'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO'
);

CREATE DATABASE IF NOT EXISTS lakekeeper.aml;

-- 파티션 days(ts)는 Flink DDL이 숨은 파티션을 못 만들어 Trino로 건다: make partition (infra/README.md).
CREATE TABLE IF NOT EXISTS lakekeeper.aml.transactions (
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
  channel           STRING
) WITH ('format-version' = '2');

-- 재시작하면 Kafka에 저장된 그룹 오프셋(체크포인트 때 커밋)에서 이어 읽는다. 처음이면 맨 앞부터.
-- 계약에 안 맞는 메시지는 잡을 멈추지 않고 null 행이 된다(ignore-parse-errors). 아래 INSERT의 WHERE가 그 행을 버린다.
CREATE TABLE tx_raw WITH (
  'connector' = 'kafka',
  'topic' = 'tx.raw',
  'properties.bootstrap.servers' = 'kafka:9092',
  'properties.group.id' = 'flink-iceberg',
  'scan.startup.mode' = 'group-offsets',
  'properties.auto.offset.reset' = 'earliest',
  'format' = 'json',
  'json.timestamp-format.standard' = 'ISO-8601',
  'json.ignore-parse-errors' = 'true'
) LIKE lakekeeper.aml.transactions (EXCLUDING ALL);

INSERT INTO lakekeeper.aml.transactions SELECT * FROM tx_raw WHERE tx_id IS NOT NULL;
