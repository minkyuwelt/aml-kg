# 라벨 적재기(eval.tx_labels, eval.patterns) 클라우드 실측
2026-12-08 · 클라우드 컨테이너(stream+query 프로필) · 브랜치 `claude/eval-labels`

클라우드에는 `data/`가 없어 합성 파일로 돌렸다. 정상 2만 행 + 사건 3개(10줄) + 특수 경우 셋:
같은 키의 Trans 행 두 개(둘 다 라벨 1), Trans에 없는 사건 줄 하나, 사건에 안 속한 라벨 1 한 건.
실제 HI-Small 508만 건·370 사건 결과는 아래 "맥 본 실행" 절에 적는다.

## 명령
```
make labels-check CSV=data/synthetic/trans.csv PATTERNS=data/synthetic/patterns.txt
make labels       CSV=data/synthetic/trans.csv PATTERNS=data/synthetic/patterns.txt
make replay       CSV=data/synthetic/trans.csv      # 같은 파일을 Kafka→Flink로도 넣어 조인 확인
make eval-count
make labels …   (두 번째, 덮어쓰기 확인)
```

## 출력 (핵심만)
매칭 결과 표(`make labels`):

| 항목 | 값 |
|---|---|
| 거래 행 / 라벨 1 거래 | 20,011 / 11 |
| 사건 / 사건 거래 줄 | 3 / 10 |
| 못 찾은 줄 / 여러 행과 겹친 줄 | 1 / 1 |
| 라벨 0인데 사건에 걸린 거래 / 두 사건에 걸린 거래 | 0 / 0 |
| 사건 없는 라벨 1 거래 | 1 |
| 읽기·매칭 / 전체 | 0.2s / 0.7s |

`make eval-count`(재생 뒤, 두 번째 `make labels` 뒤에도 같음):

| 항목 | 값 |
|---|---|
| tx_labels | 20,011 |
| laundering | 11 |
| patterns | 3 |
| joined (tx_labels ⋈ aml.transactions) | 20,011 |

`aml.transactions`는 smoke 3행 + 재생 20,011행 = 20,014(`make tx-count` kafka = iceberg). 조인이 20,011인 것은 적재기의 tx_id(CSV 행 번호)와 재생기의 tx_id가 같다는 뜻. 사건 1의 다섯 거래를 조인해 보면 ts·계좌·금액이 Patterns 줄과 일치했다.
`show columns from aml.transactions`에 `is_laundering` 없음.

## 판정
통과 기준: tx_labels = 거래 행수, joined = tx_labels, patterns = 사건 수, 겹친 라벨 1 행 모두 귀속, 두 번 돌려도 건수 같음 → **통과**

## 메모
- pyiceberg는 Lakekeeper가 내려주는 `s3.endpoint=http://seaweedfs:8333`을 내 설정보다 우선 쓴다. 컨테이너 밖(맥, 클라우드 호스트)에서는 `/etc/hosts`에 `127.0.0.1 seaweedfs`가 필요했다(infra/README.md 알아둘 것).
- 첫 `overwrite`는 빈 테이블이라 pyiceberg가 `Delete operation did not match any records` 경고 한 줄을 낸다. 무해.
- 합성 2만 행은 0.7초. 508만 행은 pyarrow 조인이라 수십 초로 예상하되 맥 실측으로 확인.

## 맥 본 실행
2026-12-08 · 맥 · 실제 HI-Small(Trans 5,078,345행, Patterns 370 사건) · `make labels-check` → `make labels` → `make eval-count`

| 항목 | 값 |
|---|---|
| 거래 행 / 라벨 1 거래 | 5,078,345 / 5,177 |
| 사건 / 사건 거래 줄 | 370 / 3,209 |
| 못 찾은 줄 / 여러 행과 겹친 줄 | 0 / 0 |
| 라벨 0인데 사건에 걸린 거래 / 두 사건에 걸린 거래 | 0 / 0 |
| 사건 없는 라벨 1 거래 | 1,968 |
| 읽기·매칭 / 전체 | 1.1s / 1.8s |

`make eval-count`: tx_labels 5,078,345 · laundering 5,177 · patterns 370 · joined 5,078,345 → **통과**.

- Patterns 3,209줄 전부 Trans 행 하나와 1:1로 맞았다. 메모에 미뤄 둔 "같은 키 겹침" 걱정은 없는 것으로 확정.
- 라벨 1 중 1,968건(38%)은 사건 밖 세탁. 사건당 평균 거래는 3,209 ÷ 370 ≈ 8.7건(메모의 "약 14건" 추정을 실측으로 교체).
- 패턴별 사건 수는 메모 2.3 표와 일치(CYCLE 54 … FAN-IN 40).
