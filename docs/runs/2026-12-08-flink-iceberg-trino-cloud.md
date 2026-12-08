# PoC P1 4단계: Flink → Iceberg(SeaweedFS) 저장 + Trino 조회, 체크포인트 복구
2026-12-08 · 클라우드 컨테이너(x86_64, dockerd 직접 기동) · 브랜치 `claude/poc-p1-iceberg`

## 명령
1. `make up P=stream`, `make up P=query`
2. `make flink-job J=02_tx_to_iceberg`
3. `make kafka-smoke` ×3 → 25초 대기 → `make tx-count`
4. `make flink-restart-tm` → `make kafka-smoke` → `make tx-count`, 중복 확인 쿼리
5. `make down` → `make up P=stream` / `P=query` → 2번 다시 → `make tx-count` → `make kafka-smoke` → `make tx-count`
6. Flink JM·TM만 restart → 2번 다시 → `make tx-count` → `make kafka-smoke` → `make tx-count`
7. `make mem`

## 출력 (핵심만)
```
aml-flink-init   skip ×5 (kafka 커넥터, iceberg runtime, iceberg aws bundle, hadoop-client-api, hadoop-client-runtime)
Job ID: ff77c67865101688fc71e566ec20e2e1   insert-into_lakekeeper.aml.transactions (RUNNING)
Completed checkpoint 11 … (1350 bytes, checkpointDuration=43 ms)
3) kafka 3 / iceberg 3
4) TM 재시작 뒤 (RUNNING) → kafka 4 / iceberg 4 → count(*) - count(distinct tx_id) = 0
5) 전체 재기동 → kafka 0(!) / iceberg 4 → 1건 전송 → kafka 1 / iceberg 5 → 중복 0
6) Flink만 재기동·재제출 → kafka 1 / iceberg 5 → 1건 전송 → kafka 2 / iceberg 6 → 중복 0
Trino: select * from transactions → 1b19ead6 | 2026-12-03 14:02:00 | A | B | 9800.0 | USD …
```

| 컨테이너 | 메모리 (잡 1개) | 한도 |
|---|---|---|
| aml-trino | 997 MiB | 2 GiB |
| aml-flink-taskmanager | 622 MiB | 2 GiB |
| aml-flink-jobmanager | 430 MiB | 1.25 GiB |
| aml-kafka | 341 MiB | 1 GiB |
| aml-seaweedfs | 160 MiB | 512 MiB |
| aml-postgres | 59 MiB | 256 MiB |
| aml-lakekeeper | 29 MiB | 512 MiB |

stream + query 합계 약 2.6 GiB.

## 판정
통과 기준: Kafka에 넣은 건수 = Trino `count(*)`, Flink 재시작 뒤에도 건수 불변·중복 0 → **통과**
(1만 건 기준은 IBM 데이터·재생기가 생긴 뒤.)

## 메모
- 첫 제출에서 `ClassNotFoundException: org.apache.hadoop.conf.Configuration`. Iceberg Flink 카탈로그는 REST여도 Hadoop 클래스를 요구한다. 의존성 내장 jar `hadoop-client-api` + `hadoop-client-runtime` 3.4.1 두 개로 해결(옛 `flink-shaded-hadoop-2-uber`는 commons-cli 충돌 사례가 있어 피함).
- 체크포인트가 `403 Access Denied`로 계속 실패하며 잡이 재시도 루프에 빠졌다. SeaweedFS 로그: "the request sets an ACL and failed the WriteAcp check". Flink의 presto S3 클라이언트가 PUT에 ACL을 붙인다. `iam.json` actions에 `WriteAcp` 추가로 해결. 그 사이 커밋되지 않은 Parquet 4개가 고아 파일로 남았다(건수 영향 없음).
- `common.yaml`의 `#` 주석이 Flink 설정 파서에 키로 들어갔다. start.sh에서 주석 줄을 걷어내고 붙인다.
- Iceberg 데이터 파일 쓰기(STS 발급 자격증명)와 Trino 읽기(`vended-credentials-enabled`)는 첫 시도에 됐다.
- **전체 재기동 뒤 Kafka 건수가 0으로 돌아갔다.** 볼륨은 `/var/lib/kafka/data`에 붙였는데 `apache/kafka` 이미지의 기본 `log.dirs`는 `/tmp/kraft-combined-logs`라 데이터가 컨테이너 안에만 있었다. PR #2부터 있던 문제. `KAFKA_LOG_DIRS: /var/lib/kafka/data`로 고친 뒤 2건 넣고 `make down`/`make up` → 2건 유지 확인. 주의: 기존 볼륨에서 경로를 바꾸면 이전 메시지는 사라진다(어차피 /tmp에 있어 남아 있지 않았음).
- 클라우드는 컨테이너 안 curl이 프록시 CA를 못 믿어 jar를 호스트에서 받아 볼륨에 넣었다. 맥에서는 `flink-init`이 그대로 받는다(5개, 약 160MB).
