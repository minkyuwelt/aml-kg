#!/usr/bin/env bash
# 토픽을 명시적으로 만든다. 이미 있으면 그대로 둔다 (--if-not-exists).
set -e
B=/opt/kafka/bin/kafka-topics.sh
S=kafka:9092
$B --bootstrap-server $S --create --if-not-exists --topic tx.raw        --partitions 4 --replication-factor 1 --config retention.ms=604800000
$B --bootstrap-server $S --create --if-not-exists --topic acct.features --partitions 4 --replication-factor 1 --config retention.ms=604800000
echo "topics:"
$B --bootstrap-server $S --list
