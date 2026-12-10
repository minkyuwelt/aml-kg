# Flink 03 잡 맥 점검: IBM 파일이 시간순이 아니라 97%가 버려짐 → 재생기 정렬
2026-12-10 · 맥(Docker Desktop) · 브랜치 `claude/flink-features`

## 명령

```
make flink-job J=03_features                       # Job ID 78af4cd6…
make features-smoke                                # FAIL (5줄 모두 None)
docker exec aml-kafka …kafka-consumer-groups.sh --describe --group flink-features   # LAG 0 ×4
make features-smoke                                # 다시 FAIL
make trino-sql Q="select min(ts), max(ts), count(*) from transactions"
make trino-sql Q="… 파일 순서(tx_id)대로 본 최대 ts보다 1시간/1일/7일 이른 행 수 …"
```

## 출력

| 항목 | 값 |
|---|---|
| 03 잡이 처음 읽은 tx.raw | 5,078,355건(4 파티션 합), LAG 0까지 몇 분 |
| transactions min / max ts | 2022-09-01 00:00 / 2022-09-18 16:18 (5,078,345건) |
| 파일 순서로 1시간 이상 늦은 행 | 4,940,717 (97.3%) |
| 1일 / 7일 이상 늦은 행 | 4,940,609 / 2,546,838 |

smoke 두 번 FAIL의 원인: smoke는 기준 시각을 "파티션별 마지막 메시지 시각(09-10쯤) + 2일"로 잡았는데, 워터마크는 이미 09-18 15:18에 가 있어 09-12·09-15 거래가 전부 늦은 거래로 버려졌다. 같은 이유로 실제 거래도 97%가 창 계산에서 빠졌다(파일 처음 몇 분 안에 09-18 행이 나와 워터마크가 뛴다).

## 조치 (같은 PR)
- 재생기(`aml_kg.replay.reader`)가 CSV 전체를 pandas로 읽어 Timestamp로 안정 정렬한 뒤 보낸다. `tx_id`는 정렬 전 행 번호 그대로(`eval.tx_labels`와 연결 유지). `--resume` 상태는 "보낸 건수"로 바뀜.
- smoke 기준 시각 = max(마지막 메시지, Flink REST 8081의 03 잡 워터마크) + 2일 0시.
- 클라우드 재검증: tx.raw·acct.features 삭제 후 재생성, 합성 20,011건 정렬 재생(2.6초), 03 잡 제출, LAG 0 뒤 smoke OK(5/5). 워터마크 조회 2022-09-10 22:54(합성 최대 ts − 1시간).
- 맥 재검증은 아래 "맥 재실행" 절에.

## 맥 재실행 (정렬 재생)

```
make replay CSV=data/raw/ibm-aml/HI-Small_Trans.csv           # 02·03 잡 제출 뒤
docker exec aml-kafka …kafka-consumer-groups.sh --describe --group flink-features
make flink-jobs                                               # 둘 다 RESTARTING
make ps                                                       # aml-flink-taskmanager 없음
docker inspect aml-flink-taskmanager --format '… ExitCode … OOMKilled …'
docker logs aml-flink-taskmanager --tail 40
```

| 항목 | 값 |
|---|---|
| 재생(정렬 포함) | 5,078,345건, 207.6초, 24,468건/초 |
| 03 잡이 읽은 뒤 멈춘 오프셋 | 30,280 / 30,047 / 30,893 / 31,441 (LAG 합 약 496만) |
| TaskManager 종료 | exit 239, OOMKilled false, `OutOfMemoryError: Java heap space` |
| 맥 Docker 메모리 | 15.6GB |

원인: 전에는 97%가 늦은 거래로 바로 버려져 창 상태가 거의 없었는데, 정렬 뒤에는 모든 행이 24시간 OVER 창 상태(힙)에 들어간다. `process.size 1536m`에서 힙은 약 430MB(관리 메모리 40%는 RocksDB 전용이라 놀고 있었다).

조치(같은 PR): `process.size 2560m`, `managed.size 128m`(힙 약 1.5GB), `mem_limit 3g`, `restart: unless-stopped`. 대안인 RocksDB 상태 백엔드(상태를 힙 밖·디스크로)는 설정이 더 들고 느려 보류. 24시간 상태가 힙에 넉넉히 들어가지 않게 되면 그때 간다.

재실행 결과(TaskManager 재기동 뒤): 아래에 추가.

## 판정
워터마크 1시간은 **시간순 입력**이 전제. 입력을 정렬하는 쪽을 택했고(지연을 7일로 늘리면 창이 실시간이 아니게 됨), 맥에서 정렬 재생 뒤 smoke OK가 나와야 통과.

## 메모
- 워터마크 지연을 데이터로 정하려던 보류 항목이 이 측정으로 끝났다: 파일 순서로는 어떤 지연도 못 맞춘다.
- IBM 생성기가 사건(패턴) 거래를 따로 붙여 쓰는 것으로 보인다. 정렬 뒤 같은 분 안 순서는 파일 순서를 유지한다.
