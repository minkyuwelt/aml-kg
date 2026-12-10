# 거래 적재기(make graph-tx) 클라우드 실측
2026-12-10 · 클라우드 컨테이너(4코어, stream+graph) · 브랜치 `claude/neo4j-transactions`

창고의 합성 거래는 20,021행(고유 tx_id 20,015)이고, 계좌 표와 따로 만들어져 from/to가 적재된 계좌가 아닌 거래가
많다. 그래서 위반 경로(규칙 9)가 실제로 돈다. 맥(실데이터 5,078,345건)은 계좌 표가 거래에서 나왔으니 위반이 거의 없어야 한다.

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
| 표본 5,000건(묶음 1) | 8.4초 | 3,390 | 2,156 ✓ |
| 본 실행 20,021건(묶음 3, 워커 4) | 16.7초 | 13,306(거래 11,116건, 전부 규칙 9) | 8,899 ✓ |
| 두 번째 실행 | 같음 | 같음 | 8,899 ✓ |
| `--resume`(묶음 1부터) | — | — | 8,899 ✓ |

`aml.graph_errors`에 `stage='transactions'` 13,306행. 그 뒤 주체 단계 위반 0건을 다시 쓰면 거래 행은 그대로 남는다
(stage별 부분 덮어쓰기 확인).

## 판정
통과 기준: 끝 검증 OK(고유 tx_id − 위반 거래 = SENT), 두 번 돌려도 같음, 위반 거래가 Neo4j에 없음(통합 테스트) → **통과**.

## 메모
- 첫 표본에서 `SENT 2,156 / 기대 2,162 다름`: 합성 거래에 같은 tx_id 행이 여러 번 있었다(재생 중복). MERGE는 tx_id로 하나만
  만드니 기대도 고유 tx_id 수로 세도록 고쳤다. 맥 실데이터에서도 Kafka 재생이 겹치면 같은 일이 생길 수 있다.
- 거래 규칙만 뽑을 때 `Graph.cbd()`(concise bounded description)를 쓰면 블랭크 노드와 `sh:in` 리스트가 함께 따라온다.
  이전 벤치마크의 "위반 2만 건"은 리스트를 안 복사해서였다.
- 맥 예상: 단일 코어 1,000건 1.3초 → 1만 건 묶음 13초, 워커 12개로 508묶음 약 9분 + 쓰기. 10~20분으로 본다.
