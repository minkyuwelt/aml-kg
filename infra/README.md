# infra/

`docker-compose.yml` 하나에 프로필 5개. 켤 때 `make up P=<프로필>`.

| 프로필 | 서비스 | 단계 |
|---|---|---|
| stream | kafka, flink-jobmanager, flink-taskmanager, lakekeeper(+postgres), seaweedfs | PoC P1 |
| query | trino | PoC P1 |
| graph | neo4j | 2주차 |
| llm | llama-server | PoC P2 |
| console | next.js, langgraph | 2주차 |

## stream 프로필 진행

| 서비스 | 상태 | 비고 |
|---|---|---|
| kafka | ✅ | `apache/kafka:4.3.0`, KRaft 단일 노드. 안쪽 `kafka:9092`, 맥에서 `localhost:9094`. 토픽 `tx.raw`, `acct.features` (파티션 4, 7일 보관) |
| kafka-init | ✅ | `kafka/create_topics.sh`로 토픽 생성 뒤 종료 |
| flink-init | ✅ | 커넥터 jar(Kafka 5.0.0-2.1, Iceberg 1.11.0)를 볼륨 `flink-jars`에 한 번 내려받음. 이미 있으면 skip |
| flink-jobmanager | ✅ | `flink:2.1.0-scala_2.12-java17`. 웹 UI `http://localhost:8081`. 잡 파일은 `flink/jobs/*.sql` |
| flink-taskmanager | ✅ | 슬롯 4 (= `tx.raw` 파티션 4) |
| lakekeeper, seaweedfs | ⏳ | |

## 포트 (맥 호스트)

| 포트 | 서비스 |
|---|---|
| 9094 | kafka |
| 8081 | flink-jobmanager 웹 UI |

## 점검 순서

1. `make up P=stream` → `make ps`에서 kafka, flink-jobmanager, flink-taskmanager가 `healthy`.
2. `make kafka-topics` → `acct.features`, `tx.raw`.
3. `make kafka-smoke` → `OK`.
4. `make flink-job J=01_print_tx` → `Job ID: …`. `make flink-jobs`에 `(RUNNING)`.
5. `make kafka-smoke` 한 번 더 → `make logs S=flink-taskmanager`에 `+I[<tx_id>, 2026-12-03T14:02, A, B, 9800.0, USD]`.

잡은 재시작하면 사라진다(체크포인트 없음). `make up` 뒤에는 4번을 다시 한다.

