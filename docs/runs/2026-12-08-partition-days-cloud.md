# aml.transactions 파티션 days(ts) 클라우드 실측
2026-12-08 · 클라우드 컨테이너(stream+query 프로필) · 브랜치 `claude/partition-days`

창고에는 smoke 3 + 합성 재생 20,011 + 소량 6 = 20,020행(`docs/runs/2026-12-08-eval-labels-cloud.md`), 2022-09-01~10 열흘치.
파티션 없이 들어간 이 테이블에 Trino로 `day(ts)`를 걸고, 돌고 있는 Flink 잡이 어떻게 반응하는지 봤다.

## 명령
```
# 1차 (손으로, 절차 확인)
docker exec aml-trino trino --catalog lakekeeper --schema aml --execute \
  "alter table transactions set properties partitioning = array['day(ts)']"
make kafka-smoke                      # 돌고 있던 잡(옛 규격)으로 1행
… "transactions$partitions" 조회       # 새 행이 ts_day=NULL 파티션에 들어감
bin/flink cancel <옛 잡>  →  make flink-job J=02_tx_to_iceberg
make kafka-smoke                      # 새 잡으로 1행 → ts_day=2022-09-07
docker exec aml-trino trino … --execute "alter table transactions execute optimize"

# 2차 (타깃으로, 컨테이너 재시작 뒤 스택을 다시 올린 상태)
make partition
make flink-job J=02_tx_to_iceberg     # 재시작으로 잡이 없어진 상태라 취소 없이 제출
make kafka-smoke
make partitions
make tx-count
```

## 출력 (핵심만)
| 단계 | 결과 |
|---|---|
| ALTER … partitioning | `SET PROPERTIES`, 즉시 |
| 옛 잡으로 쓴 행 | `{ts_day=NULL}` 파티션 1행 (잡은 제출 때 규격을 들고 있음) |
| 재제출한 잡으로 쓴 행 | `{ts_day=2022-09-07}` |
| optimize (1차, 20,020행) | 데이터 파일 5 → 10(날짜별 1개), 1.7초, 건수 변화 없음 |
| `make partition` (2차) | 두 문장 모두 실행. 파일이 이미 날짜별이라 `rewritten_data_files_count 0`, 2.4초 |
| `make partitions` | 10행(2022-09-01~10), record_count 합 20,021 = `make tx-count` iceberg 20,021 |
| smoke 1행(새 잡, 2차) | 2022-09-01 파티션 record_count 2007 → 2008, file_count 1 → 2 |

## 판정
통과 기준: 파티션 설정 뒤 (a) 기존 파일이 날짜별로 재작성되고 (b) 재제출한 잡의 새 행이 날짜 파티션으로 들어가며 (c) 건수가 변하지 않는다. → **통과**

## 메모
- Trino는 `day(ts)`, Iceberg 명세·우리 문서는 `days(ts)`. 같은 변환이고 파티션 열 이름은 `ts_day`.
- 잡 재제출이 꼭 필요하다. 바꾸기만 하면 새 행은 전부 `ts_day=NULL`로 들어가 파티션 가지치기가 안 된다.
- 순서는 `make partition`(설정 + optimize) → 잡 취소 → 재제출. optimize가 Flink 커밋과 겹치지 않게 잡은 마지막에 건드린다. 맥은 재생이 끝난 뒤라 유입이 없어 충돌 걱정이 없다.
- `partitioning = array[]`로 되돌려도 이미 날짜별로 쓰인 파일은 그 파티션 값을 유지한다(`$partitions`에 그대로 보임). 되돌리기 실험은 의미가 없었다.
- 메타 테이블 이름의 `$`는 `make trino-sql Q=…`를 거치면 셸 변수로 사라진다. Makefile 안에서는 `$$partitions`로 쓴다.

## 맥 본 실행
첫 시도 `make partition`: `SET PROPERTIES`는 되고 optimize가 `Query exceeded per-node memory limit of 499.20MB`(TableScan 164MB + LocalExchange 134MB + TableWriter 106MB)로 실패.
원인: Trino 기본 쿼리당 메모리 한도 = 힙(mem_limit 2g의 80%)의 30%. 2만 행 클라우드에서는 안 드러났다.
조치: `infra/trino/config.properties`에 `query.max-memory-per-node=2GB`, Trino `mem_limit` 2g → 4g. 클라우드에서 기동 로그 `query.max-memory-per-node 988.80MB → 2GB` 확인.
두 번째 `make partition`: `rewritten_data_files_count 17`, `added_data_files_count 18`. 잡 `32b8903c…` 취소 → 재제출 `a71a77e9…`.

`make partitions` (파일 수 전부 1):

| 날짜 | 건수 | 날짜 | 건수 |
|---|---|---|---|
| 09-01 | 1,114,921 | 09-06 | 482,089 |
| 09-02 | 754,449 | 09-07 | 482,751 |
| 09-03 | 207,382 | 09-08 | 482,773 |
| 09-04 | 207,430 | 09-09 | 654,467 |
| 09-05 | 482,650 | 09-10 | 208,325 |

꼬리: 09-11 396 · 09-12 281 · 09-13 184 · 09-14 121 · 09-15 46 · 09-16 46 · 09-17 23 · 09-18 11 (합 1,108건, 전체의 0.02%).
`make tx-count` kafka 5,078,345 = iceberg 5,078,345 (변화 없음). → **통과**

메모: 데이터 메모(`docs/data/ibm-aml-hi-small.md`)와 ADR 0007은 "10일치(09-01~10)"라고 썼는데 실제로는 09-18까지 꼬리가 있다. 양이 적어 파티션·분할에는 영향이 작지만 문서는 고쳐야 한다(별도 허락).
