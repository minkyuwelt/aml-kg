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
