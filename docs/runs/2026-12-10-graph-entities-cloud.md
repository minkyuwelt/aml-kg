# 주체 적재기(make graph-entities) 클라우드·맥 실측
2026-12-10 · 클라우드 컨테이너(4코어, stream+graph) · 브랜치 `claude/neo4j-entities`

창고에는 0주차 합성 데이터(accounts 40,013행, 주체 12,666)가 들어 있다. 실데이터 숫자는 맥에서.
GDS 플러그인은 다운로드 호스트가 막혀 로드되지 않았고(infra/README 알아둘 것) Neo4j는 떴다.

## pySHACL 속도 (설계 근거, 단일 코어, 합성 RDF)

| 검사 대상 | 속도 | 맥 전체 환산 |
|---|---|---|
| 거래 규칙만(from/to는 계좌 존재만) | 1,000건 1.3초 | 508만 건 약 1.8시간(코어 8개로 약 15분) |
| 계좌+고객+은행 전 규칙 | 1,000계좌 1.4초 | 518,581계좌 약 12분(코어 8개로 2~3분) |
| 거래+계좌를 매 묶음 함께 검사 | 1,000건 3.6초 | 약 5시간 → 기각. 주체와 거래를 다른 패스로 나눔 |

## 명령
```
make up P=graph
make graph-check
uv run aml-graph entities --limit 1000     # 표본(빈 그래프)
make graph-entities                        # 본 실행
make graph-entities                        # 두 번째: 멱등 확인
echo 1 > data/graph-entities.state && make graph-entities R=--resume   # 묶음 2부터 재개
make graph-count
make test -m integration  (tests/test_graph_entities.py 1건: Neo4j에 작은 묶음 두 번 쓰고 위반 노드가 빠지는지)
```

## 출력 (핵심만)
`--check`: 네 표 행 수, `bolt://localhost:7687 접속 OK`, disk 50.2 GB, 5.9초.

표본 1,000주체(묶음 1, 계좌 3,214): 6.4초, 위반 0, 끝 검증 8줄 OK.

본 실행(주체 12,666, 묶음 3, 워커 4): **22~27초**, 위반 0.

| 라벨/관계 | Neo4j | 기대 |
|---|---|---|
| Bank / Account | 300 / 40,013 | 같음 |
| Customer / Person / SystemEntity | 12,665 / 3,086 / 1 | 같음 |
| AT / OWNS / REPRESENTS | 40,013 / 40,012 / 3,086 | 같음 |

두 번째 실행·`--resume`(묶음 2부터) 뒤에도 수가 같다.

## 맥 본 실행 (2026-12-10, 12코어, main에 PR #22·#23 머지 뒤)

`make graph-check`: accounts 518,581 / customers 166,203 / persons 55,530 / system 4, `bolt://localhost:7688 접속 OK`.

| 명령 | 걸린 시간 | 결과 |
|---|---|---|
| `make graph-sample` (주체 1만, 묶음 2, 계좌 10,427) | 7.1초 | 위반 0, 8줄 OK, 통과 |
| `make graph-entities` (주체 166,207, 묶음 34, 워커 12) | **49.9초**(CPU 698%) | 위반 0, 8줄 OK, 통과 |

| 라벨/관계 | Neo4j = 기대 |
|---|---|
| Bank / Account | 30,470 / 518,581 |
| Customer / Person / SystemEntity | 166,203 / 55,530 / 4 |
| AT / OWNS / REPRESENTS | 518,581 / 511,822 / 55,530 |

`make graph-count`도 같은 수. 계좌 518,581 중 6,759개(= AT − OWNS)는 특수주체 4개의 계좌다.
설계 때 환산한 "코어 8개로 2~3분"보다 빨랐다(워커 12개, 묶음 34개가 고르게 분배됨).

## 판정
통과 기준: 끝 검증 전부 OK(입력 − 위반 = Neo4j), 두 번 돌려도 같음, 위반 노드가 Neo4j에 없음(통합 테스트) → 클라우드·맥 모두 **통과**.

## 메모
- 첫 판 끝 검증에서 `Bank 300 / 기대 900`: 묶음마다 은행을 다시 넣으므로 합이 아니라 고유 코드 수여야 했다. 수정.
- 통합 테스트가 은행 노드 2개를 남겼다(계좌만 `T-` 접두로 지움). 은행 코드에도 접두를 붙이고 함께 지우도록 수정.
- 묶음 3개면 워커 4개 중 1개는 놀아 병렬 효과가 작다. 맥(묶음 34개)에서 제대로 나타난다.
- 표본(`--limit`)의 끝 검증은 빈 그래프 기준이다. 적재된 뒤 표본을 돌리면 Neo4j 수가 더 많아 `미달`로 끝나지만 데이터 문제는 아니다(README에 적음).
- 맥 첫 시도는 `make up P=graph`가 7474 포트 충돌(다른 Neo4j 컨테이너)로 실패해 호스트 포트를 7475/7688로 옮겼다(PR #23). 두 번째는 stream 프로필이 내려가 있어 `--check`가 Lakekeeper(8181) 접속 거부로 실패했다. 적재는 stream+graph 둘 다 켜야 한다(README 1단계).
