#!/usr/bin/env bash
# 공용 볼륨의 커넥터 jar를 lib/에 넣은 뒤 Flink를 시작한다. 인자: jobmanager | taskmanager
set -e
cp /jars/*.jar /opt/flink/lib/
exec /docker-entrypoint.sh "$@"
