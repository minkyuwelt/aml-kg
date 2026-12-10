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
| flink-init | ✅ | jar 5개(Kafka 커넥터 5.0.0-2.1, Iceberg 런타임·AWS 번들 1.11.0, Hadoop client api·runtime 3.4.1)를 볼륨 `flink-jars`에 한 번 내려받음. 이미 있으면 skip |
| flink-jobmanager | ✅ | `flink:2.1.0-scala_2.12-java17`. 웹 UI `http://localhost:8081`. 잡 파일은 `flink/jobs/*.sql`(열은 architecture 5.1 계약). 공통 설정(체크포인트 10초 → `s3://warehouse/flink-checkpoints/`)은 `flink/common.yaml` |
| flink-taskmanager | ✅ | 슬롯 4 (= `tx.raw` 파티션 4) |
| seaweedfs | ✅ | `chrislusf/seaweedfs:4.56` mini 모드(master·volume·filer·S3 한 프로세스). 버킷 `warehouse` 자동 생성. 키·STS는 `seaweedfs/iam.json` |
| postgres | ✅ | `postgres:17-alpine`. Lakekeeper 장부 전용 |
| lakekeeper-migrate | ✅ | 장부 스키마 생성 뒤 종료 |
| lakekeeper | ✅ | `quay.io/lakekeeper/catalog:v0.15.1`. REST 카탈로그 + UI `http://localhost:8181`. 창고 `warehouse` → `s3://warehouse/iceberg/` |
| lakekeeper-init | ✅ | 부트스트랩 + 창고 등록, 저장소 설정 적용(`lakekeeper/storage.json`), 멱등 |

## query 프로필 진행

| 서비스 | 상태 | 비고 |
|---|---|---|
| trino | ✅ | `trinodb/trino:484`. 카탈로그 `lakekeeper`(`trino/lakekeeper.properties`) → Lakekeeper REST → SeaweedFS. stream 프로필이 떠 있어야 한다. 웹 UI `http://localhost:8080` |

## 포트 (맥 호스트)

| 포트 | 서비스 |
|---|---|
| 9094 | kafka |
| 8081 | flink-jobmanager 웹 UI |
| 8181 | lakekeeper REST + UI |
| 8333 | seaweedfs S3 API |
| 8080 | trino (SQL + 웹 UI) |

## 점검 순서

1. `make up P=stream` → `make ps`에서 kafka, flink-jobmanager, flink-taskmanager가 `healthy`.
2. `make kafka-topics` → `acct.features`, `tx.raw`.
3. `make kafka-smoke` → `OK`.
4. `make lake-smoke` → `OK` (Lakekeeper에 `smoke.ping` 테이블을 만들고 SeaweedFS에 메타데이터 파일이 생겼는지).
5. `make lake-ls` → `iceberg/<uuid>/metadata/00000-….metadata.json`.
6. `make flink-job J=02_tx_to_iceberg` → `Job ID: …`. `make flink-jobs`에 `(RUNNING)`. Lakekeeper에 `aml.transactions`(11열)가 생긴다.
7. `make up P=query` → `make ps`에 trino `healthy`. `make kafka-smoke` 3번 → 15초쯤 기다린 뒤 `make tx-count` → `kafka N` = `iceberg N`.
8. `make flink-restart-tm` → 잡이 마지막 체크포인트에서 스스로 이어간다(`make flink-jobs`에 `(RUNNING)`). `make kafka-smoke` 한 번 → `make tx-count` 둘 다 N+1. 중복 확인: `make trino-sql Q="select count(*) - count(distinct tx_id) from transactions"` → `0`.
9. `make flink-job J=03_features` → `Job ID: …`. `make features-smoke` → 표 5줄 전부 기대값과 같고 `OK`. 두 번 돌려도 OK(시각을 매번 뒤로 잡는다).

### 알아둘 것

- Iceberg 커밋은 체크포인트 때만(10초) 일어난다. 그 전에는 Parquet 파일만 생기고 Trino에는 안 보인다.
- 잡은 Flink를 내리면 사라진다(HA 없음). `make up` 뒤 6번·9번을 다시 한다. 같은 잡을 두 번 제출하면 둘 다 돌아 acct.features에 중복이 생긴다(`make flink-jobs`로 확인, `bin/flink cancel <id>`). 02 잡은 Kafka 그룹 오프셋(`flink-iceberg`, 체크포인트 때 커밋)에서 이어 읽어 중복이 안 생긴다.
- 03 잡의 창 결과는 워터마크(가장 늦은 ts - 1시간, 파티션 4개 중 가장 느린 것)가 그 거래의 ts를 지나야 나온다. 재생이 끝난 뒤 마지막 1시간쯤의 특징은 다음 거래가 올 때까지 안 나온다. 워터마크보다 1시간 이상 이른 거래는 버려지므로 tx.raw는 시간순이어야 한다(재생기가 정렬해 보낸다).
- 03 잡을 처음 제출하면 tx.raw를 처음부터 다 읽는다(맥 508만 건은 몇 분). 다 읽었는지는 `docker exec aml-kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 --describe --group flink-features`의 LAG 네 줄이 0인지로 본다(`no active members`는 정상). 그 뒤 smoke.
- tx.raw를 처음부터 다시 채워야 하면(순서가 틀린 재생 등): 잡 cancel → 그룹 삭제(`kafka-consumer-groups.sh … --delete --group flink-iceberg --group flink-features`) → 토픽 삭제(`kafka-topics.sh … --delete --topic tx.raw`, acct.features도) → `make up P=stream`(kafka-init이 다시 만든다) → Trino `delete from transactions` → 재생 → 6번·9번. 볼륨은 그대로라 다른 표는 남는다.
- TaskManager 메모리는 봉투별로 나뉘고(힙·관리·네트워크·JVM) 03 잡의 24시간 OVER 창 상태는 **힙**에 쌓인다. 거래 한 건이 다리 두 줄이 되어 24시간 분량 약 56만 줄이 늘 살아 있으므로 `taskmanager.memory.process.size`는 3584m(관리 메모리 128m, 힙 약 2.4GB). 1536m(힙 약 430MB)에서는 정렬된 tx.raw 전체를 넣자 `OutOfMemoryError: Java heap space`로 TaskManager가 죽었다(`docs/runs/2026-12-10-flink-features-mac.md`). `make ps`에 컨테이너가 없고 `make flink-jobs`가 RESTARTING이면 어느 서비스가 죽은 것이다.
- 메모리 한도(`mem_limit`) 합계는 약 11GB, 기준은 맥 Docker Desktop 15.6GB(compose 맨 위 주석). 상시 서비스는 `restart: unless-stopped`라 죽으면 다시 올라온다. 어떤 컨테이너가 죽었는지는 `docker inspect aml-<이름> --format '{{.State.ExitCode}} {{.State.OOMKilled}}'`(137·true = 메모리 한도 초과, 239 = Flink 자체 종료·힙 부족).
- SeaweedFS가 죽어 있으면 Flink 로그에 `Connect to seaweedfs:8333 [seaweedfs/127.0.0.1] … Connection refused`가 나온다. 컨테이너가 없으면 Docker DNS가 맥 `/etc/hosts`의 `127.0.0.1 seaweedfs` 줄로 넘기기 때문이지 Flink 설정 문제가 아니다. 03 잡은 체크포인트마다 상태 전체(수십~수백 MB)를 쓰므로 간격을 60초로 둔다(`03_features.sql` 맨 위 SET).
- 체크포인트 실패로 잡이 재시도하면 커밋 안 된 Parquet 파일이 창고에 남을 수 있다(고아 파일). 테이블 건수에는 영향 없고, 정리는 나중에 Trino `remove_orphan_files`.
- Flink DDL은 숨은 파티션(`days(ts)`, Trino 표기 `day(ts)`)을 못 만든다. 테이블이 생긴 뒤 `make partition` 한 번(파티션 설정 + 기존 파일 날짜별 재작성, 508만 건 1~2분). **돌고 있는 잡은 옛 규격으로 계속 쓰므로** 그 뒤 `bin/flink cancel <id>`와 6번(재제출)을 한다. `make partitions`로 날짜별 건수(합 = `make tx-count`)를 확인한다(`docs/runs/2026-12-08-partition-days-cloud.md`).
- `make tx-count`의 `kafka`는 토픽의 모든 메시지 수, `iceberg`는 계약에 맞는 행 수다. 계약에 안 맞는 메시지(필드 누락·타입 불일치)는 잡을 멈추지 않고 버려지므로 그만큼 차이가 난다.
- Flink·Trino가 창고에 쓸 때 쓰는 S3 임시 자격증명(STS 토큰)은 **12시간**(`lakekeeper/storage.json`의 `sts-token-validity-seconds`, SeaweedFS 최대) 뒤 만료되고 Flink는 갱신하지 못한다. 잡이 12시간 넘게 돌면 `S3Exception … access key ID … does not exist` 로 재시작을 반복하므로 `bin/flink cancel <id>` 뒤 6번(재제출). 데이터·오프셋은 보존된다(`docs/runs/2026-12-08-replayer-cloud.md`).
- 스키마를 바꿀 때는 Trino에서 `drop table transactions` 뒤 잡을 다시 제출한다(CREATE IF NOT EXISTS는 기존 테이블을 두기 때문).
- 맥에서 파이썬이 창고에 직접 쓰거나 읽을 때(`make labels`, 앞으로 Splink·평가 코드)는 `/etc/hosts`에 `127.0.0.1 seaweedfs` 한 줄이 필요하다. Lakekeeper가 내려주는 S3 주소가 컨테이너 이름(`seaweedfs:8333`)이고 pyiceberg는 그 주소를 내 설정보다 우선 쓰기 때문이다. `sudo sh -c 'echo "127.0.0.1 seaweedfs" >> /etc/hosts'` 한 번.
- `eval` 네임스페이스(`tx_labels`, `patterns`)는 Flink가 아니라 `make labels`(pyiceberg)가 만들고 매번 덮어쓴다. 스키마를 바꾸면 Trino에서 `drop table eval.tx_labels` 뒤 다시 `make labels`.

## 창고 접속 정보 (로컬 전용, 비밀 아님)

| 무엇 | 값 |
|---|---|
| S3 endpoint (컨테이너 안) | `http://seaweedfs:8333` |
| S3 endpoint (맥) | `http://localhost:8333` |
| access key / secret | `aml-access` / `aml-secret-local-only` (`seaweedfs/iam.json`) |
| 버킷 / 창고 경로 | `warehouse` / `s3://warehouse/iceberg/` |
| Lakekeeper 카탈로그 URI | `http://lakekeeper:8181/catalog` (맥: `http://localhost:8181/catalog`), warehouse `warehouse` |

Flink·Trino는 Iceberg 파일을 쓸 때 Lakekeeper에서 단기 자격증명(STS)을 받는다. 원격 서명(remote signing)은 SeaweedFS에서 안전하지 않아 껐다(Lakekeeper 문서). Flink 체크포인트 파일만 위의 고정 키로 직접 쓴다(`flink/common.yaml`). presto S3 클라이언트가 PUT에 ACL을 붙이므로 `iam.json`의 `aml`에 `WriteAcp`가 필요하다.

