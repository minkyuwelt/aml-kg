#!/usr/bin/env bash
# Flink 커넥터 jar를 공용 볼륨(/jars)에 내려받는다. 이미 있으면 건너뛴다 (멱등).
# 버전은 .claude/rules/infra.md 고정표. 바꾸면 ADR.
set -euo pipefail
M=https://repo1.maven.org/maven2
JARS=(
  "$M/org/apache/flink/flink-sql-connector-kafka/5.0.0-2.1/flink-sql-connector-kafka-5.0.0-2.1.jar"
  "$M/org/apache/iceberg/iceberg-flink-runtime-2.1/1.11.0/iceberg-flink-runtime-2.1-1.11.0.jar"
  "$M/org/apache/iceberg/iceberg-aws-bundle/1.11.0/iceberg-aws-bundle-1.11.0.jar"   # S3FileIO (AWS SDK)
  # Iceberg Flink 카탈로그가 REST여도 Hadoop Configuration 클래스를 요구한다. 의존성 내장(shaded) jar 2개.
  "$M/org/apache/hadoop/hadoop-client-api/3.4.1/hadoop-client-api-3.4.1.jar"
  "$M/org/apache/hadoop/hadoop-client-runtime/3.4.1/hadoop-client-runtime-3.4.1.jar"
)
cd /jars
for url in "${JARS[@]}"; do
  f=$(basename "$url")
  if [ -s "$f" ]; then echo "skip  $f"; continue; fi
  echo "fetch $f"
  curl -fsSL --retry 3 -o "$f.part" "$url"
  mv "$f.part" "$f"
done
ls -l /jars
