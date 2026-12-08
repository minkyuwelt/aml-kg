-- 두 번째 Flink 잡: tx.raw(Kafka)를 읽어 Iceberg 테이블 aml.transactions(SeaweedFS)에 쓴다.
-- 커밋은 체크포인트 때만 일어난다 (flink/common.yaml, 10초). 그 사이 데이터는 Trino에 안 보인다.

-- Lakekeeper REST 카탈로그. S3 자격증명은 Lakekeeper가 테이블마다 단기 발급(STS)한다.
CREATE CATALOG lakekeeper WITH (
  'type' = 'iceberg',
  'catalog-type' = 'rest',
  'uri' = 'http://lakekeeper:8181/catalog',
  'warehouse' = 'warehouse',
  'io-impl' = 'org.apache.iceberg.aws.s3.S3FileIO'
);

CREATE DATABASE IF NOT EXISTS lakekeeper.aml;

-- 열은 01_print_tx.sql의 tx_raw와 같다. 실제 데이터(IBM AML)를 본 뒤 11열로 바꾼다.
-- 파티션 days(ts)는 Flink DDL이 숨은 파티션을 못 만들어 그때 Trino로 건다.
CREATE TABLE IF NOT EXISTS lakekeeper.aml.transactions (
  tx_id    STRING,
  ts       TIMESTAMP(3),
  `from`   STRING,
  `to`     STRING,
  amount   DOUBLE,
  currency STRING
) WITH ('format-version' = '2');

-- 재시작하면 Kafka에 저장된 그룹 오프셋(체크포인트 때 커밋)에서 이어 읽는다. 처음이면 맨 앞부터.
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
  'properties.group.id' = 'flink-iceberg',
  'scan.startup.mode' = 'group-offsets',
  'properties.auto.offset.reset' = 'earliest',
  'format' = 'json',
  'json.timestamp-format.standard' = 'ISO-8601'
);

INSERT INTO lakekeeper.aml.transactions SELECT * FROM tx_raw;
