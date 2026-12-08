# 0006. tx.raw 계약 11필드 고정, 세탁 라벨은 스트림 밖
2026-12-08 · 채택

## 상황
IBM AML HI-Small 실제 파일을 확인했다(`docs/data/ibm-aml-hi-small.md`). 거래 CSV는 11열이고 거래 ID가 없으며, 세탁 라벨(`Is Laundering`)이 거래마다 붙어 있다. 그동안 `docs/architecture.md` 5.1의 `tx.raw` 계약은 데이터를 보기 전에 짐작으로 적은 9필드였고, Flink 잡은 임시 6열이었다.

## 결정
1. `tx.raw` 메시지는 CSV의 라벨 뺀 10열 + `tx_id` = **11필드**. 이름은 영어 snake_case. 은행 코드는 문자열. 금액은 소수 둘째 자리 정수형(DECIMAL(18,2)).
2. `tx_id`는 **Trans CSV의 행 번호**(머리글 제외, 1부터). 재생기가 붙인다. 재실행해도 같은 값이라 중복 제거의 키가 된다.
3. 세탁 라벨과 Patterns 사건은 Kafka·`aml` 네임스페이스·그래프에 **들어가지 않는다**. 별도 적재기가 CSV에서 바로 Iceberg `eval` 네임스페이스(`eval.tx_labels`, `eval.patterns`)에 넣고, 학습·평가 코드만 읽는다.
4. Iceberg `aml.transactions`는 같은 11열. 파티션 `days(ts)`는 Flink DDL이 못 만들어 Trino에서 건다(`make partition`, `infra/trino/partition_transactions.sql`).

## 이유
- F1(실시간 유입)·N1(근거): 스트림을 지나는 모든 부품(Flink, 그래프 적재기, 에이전트)이 라벨을 볼 수 없게 **경로 자체를 끊는 것**이 "학습·평가만 읽는다" 규칙(`.claude/rules/safety.md`)을 코드 검토가 아니라 구조로 지키는 방법이다.
- C1(1인·4주): 계약을 지금 고정해야 재생기·Flink·그래프 적재기를 병렬로 만들 수 있다.
- 행 번호 ID: 해시보다 읽기 쉽고(`tx:10482`), 근거 ID로 화면에 보여도 짧다.

## 탈락 후보와 그쪽이 나았을 조건
- 라벨을 `transactions`에 열로 두고 "읽지 않기"로 약속: 코드가 적고 조인이 쉽다. 혼자 쓰는 분석용이면 그게 낫다. 조사관 화면·LLM 입력이 있는 제품 구조라 탈락.
- `tx_id` = 11열 내용 해시: 행 순서가 바뀌는 입력(여러 파일 합치기)이면 해시가 낫다. 입력이 파일 하나라 탈락.
- 금액 DOUBLE: Flink·JSON에 더 단순. 합계·임계값 비교에서 센트 오차가 생겨 탈락.

## 결과·확인 방법
`02_tx_to_iceberg.sql`과 `scripts/kafka_smoke.py`가 11필드로 맞고, `make tx-count`가 일치한다. 라벨 적재기는 별도 PR(`src/aml_kg/labels/`, `make labels`)로 만들었다. `tx.raw` 계약·Flink 잡·재생기에 `is_laundering`이 없음은 `tests/test_labels.py`가 고정한다. Neo4j 쪽은 그래프 PR에서 같은 테스트를 더한다.
