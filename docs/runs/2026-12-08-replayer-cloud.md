# 재생기(CSV → tx.raw) 클라우드 점검

2026-12-08 · 클라우드 컨테이너. 실제 CSV가 없어 같은 머리글의 합성 CSV로 확인했다. 500만 건 본 실행은 맥에서 한다.

## 결과

| 확인 | 결과 |
|---|---|
| `--check` (50행 표본) | 머리글 일치, 첫 행 11필드 출력, 금액 Decimal 변환 OK |
| `--limit 20` → `--resume` | 1~20 보낸 뒤 21~50 이어 보냄. `data/replay.state`=20 → 50 |
| 건수 | Kafka 6→56, Iceberg 4→54 (+50 = +50) |
| Trino `where tx_id between 1 and 50` | count 50, distinct 50, min 1, max 50, ts null 0 |
| 금액 합계 | Trino `sum(amount_paid)` 2,363,332.92 = CSV 합계 (센트까지 일치) |
| 은행 코드 | `022`, `011` 앞자리 0 보존 |
| 열 목록 | 11열. `is_laundering` 없음 |
| 처리량 (합성 20만 행) | 17.6초, 초당 11,371건. Kafka +200,000 = Iceberg +200,000 |

500만 건 예상: 약 7~8분(맥 성능에 따라 다름).

## 메모

- 금액은 CSV 문자열을 그대로 JSON 문자열로 보낸다. Flink JSON 포맷이 문자열을 DECIMAL(18,2)로 읽는 것을 Trino 합계로 확인했다. float로 바꾸면 센트 오차가 생기므로 쓰지 않는다.
- `--resume`는 1만 건마다 flush한 뒤 마지막 tx_id를 적는다. 끊긴 지점 직전 1만 건 안쪽은 다시 보낼 수 있으나 tx_id가 같아 중복 제거 키가 된다. 지금은 Flink가 중복을 걸러내지 않으므로 그 구간은 Kafka·Iceberg 둘 다 중복될 수 있다. 본 실행에서 끊기면 `make nuke` 뒤 처음부터가 가장 깨끗하다.
- 컨테이너를 다 내렸다 올리면 Flink 잡은 다시 제출해야 한다(`make flink-job J=02_tx_to_iceberg`). 이전 체크포인트에서 이어가는 건 TM 재시작 때만이다.

## 맥 본 실행 (2026-12-08, 민규)

`make nuke` → stream 기동 → 잡 제출 → query 기동 → `make replay`.

| 항목 | 값 |
|---|---|
| 보낸 건수 | 5,078,345 (tx_id 1 ~ 5,078,345) |
| 걸린 시간 | 166.2초, 초당 30,563건 |
| `make tx-count` | kafka 5,078,345 = iceberg 5,078,345 |

`--check`의 첫 행은 EDA 메모 2.1의 표본과 글자까지 같았다. 처리량은 클라우드 합성 시험(초당 11k)의 약 3배.

### 중간에 겪은 장애: STS 토큰 1시간 만료
표본 1만 건 전, 03:16에 제출해 둔 Flink 잡이 04:50부터 `RESTARTING`을 반복했고 Trino도 메타데이터 파일을 못 읽었다. JobManager 로그: `S3Exception: The access key ID you provided does not exist in our records (403)`. 컨테이너 재시작은 없었다(`Up 2 hours`).
원인: Lakekeeper가 Flink에 발급하는 S3 임시 자격증명 수명이 창고 설정 `sts-token-validity-seconds`=3600이고, Flink 잡은 제출 시점의 자격증명을 들고 있다가 만료 뒤 쓰기를 거부당한다. 재시작으로는 안 풀린다. `iam.json`의 `tokenDuration`은 이 수명에 영향이 없다(클라우드에서 확인). 잡을 취소하고 다시 제출하면 복구된다(Kafka 그룹 오프셋이 체크포인트 때 커밋돼 중복 없음: 10,003 = 10,003).
근본 해결은 별도 PR(클라우드에서 15분 토큰으로 재현 실험 뒤).
