# PoC P1 맥 실측: stream 프로필(Kafka · Flink · 창고) 전체
2026-12-08 · 맥북 M6 32GB, Docker Desktop 16GB 할당 · 브랜치 `claude/poc-p1-lake`

## 명령
1. `make check` → `uv sync --all-extras` → `make up P=stream` (이미지 6개 첫 다운로드 포함 약 2분)
2. `make ps`
3. `make kafka-smoke` → `make flink-job J=01_print_tx` → `make kafka-smoke` → `make logs S=flink-taskmanager`
4. `make lake-smoke`
5. `make mem`

## 출력 (핵심만)
```
make ps      kafka, flink-jobmanager, flink-taskmanager, seaweedfs, postgres, lakekeeper  Up (healthy)
kafka-smoke  sent/recv tx_id=f7f1f46a partition=2 offset=0   took 0.6s   OK
flink-job    Job ID: 1d9ecd58e0d925d938d416c1f2bea1dc
TM 로그      +I[f7f1f46a, 2026-12-03T14:02, A, B, 9800.0, USD]
             +I[0b752efc, 2026-12-03T14:02, A, B, 9800.0, USD]
lake-smoke   warehouse → prefix 01a25335-…  table smoke.ping  seaweedfs metadata file exists  OK
```

| 컨테이너 | 메모리 | 한도 |
|---|---|---|
| aml-flink-taskmanager | 880 MiB | 2 GiB |
| aml-flink-jobmanager | 807 MiB | 1.25 GiB |
| aml-kafka | 392 MiB | 1 GiB |
| aml-seaweedfs | 166 MiB | 512 MiB |
| aml-postgres | 62 MiB | 256 MiB |
| aml-lakekeeper | 28 MiB | 512 MiB |

stream 프로필 합계 약 2.3 GiB (잡 1개 실행 중). 클라우드 유휴 실측(1.4 GiB)보다 Flink 두 컨테이너가 각각 약 400 MiB 높다.

## 판정
- P1 1~3단계(Kafka 송수신, Kafka → Flink print, Lakekeeper → SeaweedFS 메타데이터) 세 점검 모두 **통과**. 클라우드와 같은 결과.
- P3 메모리: stream 2.3 GiB ≪ 10 GiB 기준 → RisingWave 백업 불필요.

## 메모
- 맥에는 이전 프로젝트 컨테이너(dartkg-neo4j 2.4 GiB, db-neo4j 0.8 GiB, db-pg)가 함께 돌고 있었다. 이 프로젝트 외 사용량 약 3.3 GiB. `graph`·`query` 프로필을 올릴 때는 멈춰 두는 것이 좋다.
- Flink 메모리가 클라우드보다 높은 것은 잡 실행 중 측정(클라우드는 유휴)과 arm64 JVM 차이로 본다. 한도 안이라 조정 없음.
- P1 남은 것: Flink → Iceberg 적재 잡, Trino 조회. 통과 기준(1만 건 재생, count 일치, 재실행 중복 없음)은 다음 PR에서.
