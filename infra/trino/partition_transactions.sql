-- aml.transactions에 숨은 파티션 day(ts)를 건다. Flink DDL은 숨은 파티션을 못 만들어 Trino로 건다.
-- Trino는 day(ts), Iceberg 명세는 days(ts)로 쓰지만 같은 변환이다. 파티션 열 이름은 ts_day.
-- 돌고 있는 Flink 잡은 옛 규격으로 계속 쓰므로 이 파일을 돌린 뒤 잡을 취소하고 다시 제출한다 (infra/README.md).
ALTER TABLE transactions SET PROPERTIES partitioning = ARRAY['day(ts)'];
-- 이미 들어 있는 파일을 날짜별로 다시 쓴다. 건수는 변하지 않는다.
ALTER TABLE transactions EXECUTE optimize;
