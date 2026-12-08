# tx.raw 11필드 계약으로 Flink → Iceberg 재검증
2026-12-08 · 클라우드 컨테이너(x86_64) · 브랜치 `claude/data-contract`

## 명령
1. `make nuke` → `make up P=stream` / `P=query` (깨끗한 볼륨)
2. `make flink-job J=02_tx_to_iceberg` → `make kafka-smoke` ×3 → 25초 → `make tx-count`
3. 계약에 안 맞는 메시지 `{"tx_id": "bad2"}`를 콘솔 프로듀서로 넣고 → `make kafka-smoke` → `make tx-count`

## 출력 (핵심만)
```
Job ID: bfc1f710420e9e18abd535d932ec7427 (RUNNING)
kafka 3 / iceberg 3
show columns: tx_id bigint, ts timestamp(6), from_bank varchar, …, amount_paid decimal(18,2), …, channel varchar  (11열)
행: -910326054 | 2022-09-01 00:20:00 | 010 | 8000EBD30 | 001 | 3697.34 | US Dollar | Cheque   ← 은행 코드 앞 0 유지
잘못된 메시지 뒤: (RUNNING), kafka 6 / iceberg 4, tx_id is null 행 0
```

## 판정
통과 기준: 11열 스키마로 Kafka 건수 = Iceberg 건수, 잘못된 메시지에도 잡이 멈추지 않음 → **통과**

## 메모
- 옛 6필드 점검 메시지가 Kafka에 남아 있으면 새 잡이 `Fail to deserialize at field: tx_id`로 재시작 루프에 빠진다. `json.ignore-parse-errors = true`로 잡은 살리고, 그 결과 생기는 null 행은 `INSERT … WHERE tx_id IS NOT NULL`로 버린다. 둘 다 있어야 한다(옵션만 켜면 null 행이 테이블에 들어갔다).
- 맥에도 PR #5 때 넣은 6필드 메시지가 남아 있다. 이 브랜치로 바꾼 뒤 `make nuke`로 시작하는 것이 깨끗하다(잃는 데이터는 점검 메시지뿐).
- `make nuke`는 jar 볼륨도 지운다. 맥에서는 `flink-init`이 다시 받는다(약 160MB, 1~2분).
