#!/usr/bin/env bash
# Flink 기동 공통. 인자: jobmanager | taskmanager
#  1) 공용 볼륨의 커넥터 jar를 lib/에 넣는다
#  2) 공통 설정(common.yaml, 주석 제외)을 compose의 FLINK_PROPERTIES 앞에 붙인다
#  3) 체크포인트용 S3 파일시스템 플러그인(이미지에 포함)을 켠다
set -e
cp /jars/*.jar /opt/flink/lib/
export FLINK_PROPERTIES="$(grep -v '^ *#' /init/common.yaml)
${FLINK_PROPERTIES:-}"
export ENABLE_BUILT_IN_PLUGINS=flink-s3-fs-presto-2.1.0.jar
exec /docker-entrypoint.sh "$@"
