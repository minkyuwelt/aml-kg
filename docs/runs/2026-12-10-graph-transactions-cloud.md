# 거래 적재기(make graph-tx) 클라우드 실측
2026-12-10 · 클라우드 컨테이너(4코어, stream+graph) · 브랜치 `claude/neo4j-transactions`

창고의 합성 거래는 20,021행(고유 tx_id 20,015). 맥 실데이터는 5,078,365건.

**은행 코드 앞 0 버그(PR #25 → 수정 PR)**: 거래 은행 코드는 `010`처럼 앞 0이 붙고 계좌 id는 `10:…`(architecture 5.2)인데
첫 판은 그대로 붙여 비교해 맥 표본 10만 건이 **전부** 규칙 9 위반(위반 20만, SENT 0)이었다. 끝 검증은 0 = 0으로 통과라
보였다. 고친 것: `_with_ids`가 앞 0을 떼고, 끝 검증은 기대 0을 통과로 치지 않는다. 아래 숫자는 고친 뒤 것이다.

## 명령
```
make graph-tx-check
uv run aml-graph transactions --limit 5000   # 표본(SENT 없는 상태)
make graph-tx                                # 본 실행
make graph-tx                                # 두 번째: 멱등 확인
echo 0 > data/graph-transactions.state && make graph-tx R=--resume   # 묶음 1부터 재개
make test  (tests/test_graph_transactions.py 3건 + 통합 1건)
```

## 출력 (핵심만)
`--check`: transactions 20,021, `bolt://localhost:7688 접속 OK`, Neo4j 라벨·관계 수(주체 적재 결과), disk 50.2 GB.

| 실행 | 걸린 시간 | 위반 행 | SENT = 기대 |
|---|---|---|---|
| 표본 5,000건(묶음 1) | 8초 | 8 | 4,990 ✓ |
| 본 실행 20,021건(묶음 3, 워커 4) | 20.2초 | 8(거래 4건, 규칙 9: 은행 코드가 빈 합성 계좌) | 20,011 ✓ |
| 두 번째 실행·`--resume`(고치기 전 판에서 확인) | 같음 | 같음 | 같음 ✓ |

고치기 전 판(from_id를 그대로 붙임)은 위반 13,306행·SENT 8,899로, 우연히 맞은 것이었다.
`aml.graph_errors`에 `stage='transactions'` 행을 쓴 뒤 주체 단계 위반 0건을 다시 써도 거래 행은 남는다(stage별 부분 덮어쓰기 확인).

## 판정
통과 기준: 끝 검증 OK(고유 tx_id − 위반 거래 = SENT), 두 번 돌려도 같음, 위반 거래가 Neo4j에 없음(통합 테스트) → **통과**.

## 맥 표본 (고치기 전, 2026-12-10)
`make graph-tx-check`: transactions 5,078,365, Account 518,581. `make graph-tx-sample`(10만 건, 묶음 10, 워커 12): 18.0초, 위반 200,000, SENT 0 → 버그 발견. 고친 뒤 실측은 아래에 추가.

## 메모
- 첫 표본에서 `SENT 2,156 / 기대 2,162 다름`: 합성 거래에 같은 tx_id 행이 여러 번 있었다(재생 중복). MERGE는 tx_id로 하나만
  만드니 기대도 고유 tx_id 수로 세도록 고쳤다. 맥 실데이터에서도 Kafka 재생이 겹치면 같은 일이 생길 수 있다.
- 거래 규칙만 뽑을 때 `Graph.cbd()`(concise bounded description)를 쓰면 블랭크 노드와 `sh:in` 리스트가 함께 따라온다.
  이전 벤치마크의 "위반 2만 건"은 리스트를 안 복사해서였다.
- 맥 예상: 단일 코어 1,000건 1.3초 → 1만 건 묶음 13초, 워커 12개로 508묶음 약 9분 + 쓰기. 10~20분으로 본다.
