# 데이터 아키텍처

이 문서는 **현재 구현 기준**으로 데이터가 어디서 들어와 어디를 거쳐 무엇이 되는지를 적는다. 계획과 비교는 `docs/tech-stack.md`. 처음 나오는 기술에는 한 줄 설명을 붙였다.

## 1. 한눈에 보기

```mermaid
flowchart LR
  CSV[(IBM AML CSV<br/>거래 500만 건)]
  KYC[(합성 KYC<br/>고객·법인)]
  OS[(OpenSanctions<br/>제재 명단 + Pairs)]

  subgraph 유입
    RP[재생기<br/>Python]
  end
  subgraph 벨트
    K[(Kafka<br/>tx.raw / acct.features)]
  end
  subgraph 창고["창고 (레이크하우스)"]
    FL[Flink SQL<br/>원본 보관 · 시간 창]
    IC[(Iceberg 테이블<br/>SeaweedFS + Lakekeeper)]
    TR[Trino<br/>SQL 조회]
  end
  subgraph 관계도
    LD[그래프 적재기<br/>SHACL 검사]
    NE[(Neo4j + GDS)]
  end
  subgraph 판단
    SP[Splink → LLM<br/>제재 매칭]
    MD[XGBoost / GNN<br/>점수]
    TR3[구간 분류<br/>코드]
  end
  subgraph 조사
    AG[LangGraph 에이전트<br/>근거 꾸러미 → STR 초안]
    LL[llama-server<br/>Qwen3.5-9B, Metal]
    UI[조사관 콘솔<br/>Next.js]
  end

  CSV --> RP --> K
  K --> FL --> IC --> TR
  FL -->|acct.features| K
  K --> LD --> NE
  KYC --> LD
  OS --> SP --> NE
  NE --> MD
  TR --> MD
  K -->|acct.features| MD
  MD --> TR3 --> UI
  UI --> AG
  AG <--> LL
  AG --> NE
  AG --> TR
```

## 2. 들어오는 데이터

| 데이터 | 출처·라이선스 | 모양 | 역할 |
|---|---|---|---|
| IBM AML HI-Small | Kaggle, CDLA-Sharing-1.0 | 거래 약 508만 건(11열), 계좌→주체 약 52만 행, 세탁 사건 370개. 자세히 `docs/data/ibm-aml-hi-small.md` | 유일한 거래 원천. 합성이며 정답 라벨 있음 |
| 합성 KYC | 우리가 생성 | accounts의 주체(Entity)에 이름·생년·국적·대표자를 덧붙임 | IBM 데이터에 없는 "사람" 정보. 고객 300명 이름에 제재 명단 변형을 심음(`make plant`) |
| OpenSanctions | CC BY-NC 4.0 | 제재 대상 인물·단체. 자세히 `docs/data/opensanctions.md` | 매칭 대상 명단 |
| OpenSanctions Pairs | CC BY-NC 4.0 | "두 기록이 같은 실체인가" 사람 정답 쌍 755,540개 | 매칭 정확도의 1차 정답지 |
| FIBO 일부 | MIT | 금융 용어 정의(온톨로지) | 그래프 스키마와 SHACL 규칙의 용어 출처 |

## 3. 데이터가 머무는 곳 세 군데

같은 거래가 세 곳에 서로 다른 모양으로 있다. 각각의 역할이 다르다.

| | Kafka | Iceberg | Neo4j |
|---|---|---|---|
| 역할 | 통로(컨베이어 벨트) | 원본 창고 | 관계 복사본 |
| 모양 | 메시지 줄(토픽) | 열 지향 표(Parquet) | 점과 선 |
| 보관 | 7일 뒤 삭제 | 영구, 스냅샷으로 시점 복원 | 언제든 지우고 Iceberg에서 재생성 |
| 잘하는 것 | 여러 소비자에게 순서대로 전달 | 대용량 SQL, 시점 되돌리기 | 경로·순환·이웃 탐색 |
| 읽는 쪽 | Flink, 그래프 적재기 | Trino, PyIceberg | 에이전트, GDS, 콘솔 |

## 4. 단계별 흐름

거래 하나(예: `tx_id=10482`, 2022-09-03 14:02, 계좌 A→B, 9,800 US Dollar, ACH)를 따라간다.

| # | 단계 | 기술 | 들어오는 것 | 나가는 것 |
|---|---|---|---|---|
| 1 | 재생 | Python (`aml_kg.replay`) | CSV 전체(Timestamp로 안정 정렬) | Kafka `tx.raw` 메시지(시간순, 라벨 제거, `tx_id`=원래 행 번호), 키=보낸 계좌 |
| 2 | 원본 보관 | Flink SQL → Iceberg | `tx.raw` | `transactions` 테이블 새 스냅샷 |
| 3 | 시간 창 특징 | Flink SQL | `tx.raw` | `acct.features` 메시지 (계좌별 창 집계) |
| 4 | 그래프 적재 | Python + pySHACL → Neo4j | Iceberg `accounts`·`kyc_*`(주체), `transactions`(거래) | 노드·관계 MERGE, 검사 실패는 `graph_errors` |
| 5 | 그래프 분석 | Neo4j GDS | 그래프 전체 | 계좌 속성: 커뮤니티 ID, 중심성 |
| 6 | 제재 매칭 | Splink(Fellegi-Sunter, ADR 0019). 경계 구간(0.3~0.8)은 수만 센다, LLM 판정은 실측 뒤 결정 | `kyc_customers`, `sanctions`, `sanction_names` | `aml.name_matches` 확률·가중치 설명. 에이전트 `check_sanctions`가 읽음 |
| 7 | 점수 | `account_day_features` + Neo4j 그래프 속성(GDS 2열, GARG 17열 `aml-detect garg` ADR 0012, GNN 33열 `aml-detect gnn` ADR 0013) → XGBoost, MLflow 기록 | 3·5·6의 특징 + 라벨(학습 시) | 경보 점수 |
| 8 | 구간 분류 | Python 상수 경계 | 점수 | 🟢/🟡/🔴 + 근거 ID 목록 |
| 9 | 조사 | LangGraph + llama-server (`aml-agent draft`, ADR 0015) | 경보(계좌, 날짜) | 도구 4개 → 초안 → 인용 검사(최대 3회) → `str_drafts` draft → 승인·반려 interrupt |
| 10 | 화면 | Next.js + AG-UI | 8·9의 결과 | 경보 큐, 그래프, 승인 버튼 (MCP 공개는 ADR 0017로 제외) |

## 5. 계약 (서로 다른 부품이 주고받는 형식)

### 5.1 Kafka 메시지

`tx.raw` (키: `from_account`) — IBM CSV의 라벨 뺀 10열 + `tx_id`(CSV 행 번호). 11필드, ADR 0006.
```json
{"tx_id": 10482, "ts": "2022-09-03T14:02:00",
 "from_bank": "011", "from_account": "8000EBD30", "to_bank": "022", "to_account": "8000F5340",
 "amount_paid": 9800.00, "currency_paid": "US Dollar",
 "amount_received": 9800.00, "currency_received": "US Dollar", "channel": "ACH"}
```
은행 코드는 원본 보존을 위해 문자열(앞 0이 1~2개 붙어 있음. 계좌 키를 만들 때는 뗀다, 5.2 `accounts`). 금액은 DECIMAL(18,2). `channel`은 CSV `Payment Format` 7가지 그대로. **세탁 라벨은 없다.**

`acct.features` (키: `account`) — Flink 03 잡(`infra/flink/jobs/03_features.sql`)이 거래마다 내보냄. 거래 한 건 = 보낸 계좌·받은 계좌 각 한 줄
```json
{"account": "A", "window_end": "2022-09-03T14:02:00",
 "cnt_24h": 7, "sum_24h": 41200.00, "cnt_under_threshold_24h": 3, "rapid_out_ratio_2h": 0.98}
```
창은 거래 시각(`ts`, 이벤트 시간) 기준 OVER 창("이 거래 앞 N시간"). `window_end` = 그 거래의 `ts`. 건수(`cnt_*`)는 전 통화를 세고 금액(`sum_*`, 문턱 건수, 비율)은 달러(`US Dollar`) 거래만 더한다(ADR 0010: 통화를 섞지 않되 사건을 빠뜨리지 않기 위해).

| 열 | 뜻 |
|---|---|
| `cnt_24h`, `sum_24h` | 24시간 안에 이 계좌가 **보낸** 건수·금액 합(`amount_paid`) |
| `cnt_under_threshold_24h` | 그중 9,000 ≤ 금액 < 10,000인 건수(신고 기준 1만 바로 아래로 쪼개기) |
| `rapid_out_ratio_2h` | 2시간 안에 보낸 금액 ÷ (보낸 + 받은 금액). 1에 가까우면 받자마자 내보내는 경유 계좌. 둘 다 0이면 0 |

워터마크는 `ts - 1시간`: 그보다 옛 거래가 뒤늦게 오면 창 계산에서 빠진다. 마지막 거래들의 결과는 모든 파티션에 더 늦은 거래가 와야 나온다(`scripts/features_smoke.py`).

### 5.2 Iceberg 테이블 (카탈로그 `lakekeeper`, 네임스페이스 `aml`)

| 테이블 | 키 | 파티션 | 내용 |
|---|---|---|---|
| `transactions` | `tx_id` | `days(ts)` | `tx.raw`와 같은 11열. 라벨 없음 |
| `accounts` | `account_id` (= `BankID:number`) | — | accounts CSV 원본. 은행 코드는 Bank ID 그대로(앞 0 없음), 거래 쪽이 앞 0을 떼서 맞춤. 주체 ID·유형·원본 이름 |
| `kyc_customers` | `entity_id` | — | 합성(Faker, 시드 = entity_id): 고객 4종의 이름·생년·국적. `make kyc` |
| `kyc_persons` | `person_id` | — | 합성: 법인 대표자 1명, `represents` = entity_id |
| `kyc_system_entities` | `entity_id` | — | country·direct 주체. 원본 이름, 합성 없음(ADR 0008) |
| `sanctions` | `entity_id` | — | OpenSanctions `sanctions` 데이터셋의 Person·Company·Organization(target만). caption·생년·국적 첫 값·snapshot. `make sanctions` |
| `sanction_names` | `(entity_id, name)` | — | 엔티티의 이름 1개 1행, kind = name/alias/weakAlias. 매칭은 이 표에 |
| `account_day_features` | `(account, day)` | `day` | 7단계 입력(문제지). 그날 요약 6열(보낸·받은 건수·금액, 상대 계좌 수, 달러 외 건수) + 24시간·2시간 창 4열(`acct.features`와 같은 정의, 그날 마지막 거래 시점 값). 건수는 전 통화(ADR 0010), 금액은 데이터에서 센 환율표로 달러 환산(ADR 0026, 비트코인은 ADR 0028). + `roundtrip_gap_h`(보낸 돈이 72시간 안에 돌아온 날, 걸린 시간. 없으면 −1. ADR 0025). 라벨 없음. Trino가 계산해 바로 씀. `make features` |
| `name_matches` | `(customer_id, sanction_id)` | — | 6단계 결과: 고객 ↔ 제재 엔티티 쌍의 `probability`, `match_weight`, `explanation`("이름 완전 일치 +16.0, 생년 다름 -1.2, …"). 확률 ≥ 0.3만, 쌍당 1행. 가중치는 `data/match/model.json`. `make match` (ADR 0019) |
| `alerts` | `(model, account, alert_date)` | — | 평가 기간 (계좌, 날짜)마다 `score`, `tier`(green/yellow/red, `aml-detect tiers`가 코드 상수 경계로 채움, ADR 0011. 기본 모델의 green은 기준선 점수도 GREEN 아래일 때만, ADR 0022), `evidence_ids`(행 `feat:계좌:날짜` + 기여 상위 3열), `snapshot_id`(거래 표 스냅샷). `model`별로 덮어씀(`xgb_tabular` 11열 / `xgb_graph` 13열 기준선 / `xgb_garg` 30열 / **`xgb_gnn` 46열 기본 모델**, ADR 0013). ADR 0007 |
| `str_drafts` | `draft_id` | — | 초안 본문, 인용 ID, `status: draft/approved/rejected` |
| `graph_errors` | `(stage, batch, node)` | — | SHACL 위반 노드(URI)·규칙 번호·경로·메시지. Neo4j에 안 들어간 것. `stage`(entities/transactions)별로 그 단계 적재기가 자기 행만 덮어씀 |

네임스페이스 `eval` (학습·평가 코드만 읽음, ADR 0006):

| 테이블 | 키 | 내용 |
|---|---|---|
| `tx_labels` | `tx_id` | `is_laundering`, 속한 `pattern_id` |
| `patterns` | `pattern_id` | 패턴 종류(8종), 거래 수, 시작·끝 시각 |
| `sanction_pairs` | `pair_id` | OpenSanctions Pairs 755,540쌍: 양쪽 엔티티(id·schema·이름 목록·생년·국적)와 `judgement`. 매칭 1차 정답지 |
| `str_drafts` | `draft_id` | STR 초안: `account, alert_date, body, cited_ids, status(draft/approved/rejected), created_at, decided_at`. 인용 검사 통과분만. 제출 없음(ADR 0014) |
| `planted_matches` | `customer_id` | 심은 변형 정답: 어느 고객 이름이 어느 제재 엔티티의 어떤 변형(typo/swap/squash)인지. `make plant` |

### 5.3 그래프 스키마 (Neo4j)

노드: `Account{id, bank, number, owner_kind}`(`id` = `bank:number`. 계좌 번호는 은행을 넘어 유일하지 않다, `docs/runs/2026-12-08-account-key-mac.md`) · `Customer{id, name, dob, nationality, kind: individual/corporation/partnership/sole_proprietorship}` · `SystemEntity{id, kind: country/direct}`(ADR 0008) · `Person{id, name, dob, nationality}`(대표자) · `Bank{code, name}` · `SanctionedEntity{os_id, name, ...}`
관계: `(:Account)-[:SENT{tx_id, ts, amount_paid, currency_paid, amount_received, currency_received, channel}]->(:Account)` · `(:Customer)-[:OWNS]->(:Account)` · `(:Person)-[:REPRESENTS]->(:Customer)` · `(:Account)-[:AT]->(:Bank)` · `(:Customer)-[:MAY_MATCH{p, reasons}]->(:SanctionedEntity)`
`SystemEntity`는 `OWNS`를 갖지 않는다. GDS는 `owner_kind = system` 계좌를 뺀 투영에서 돈다. 투영은 계좌 쌍 사이 `SENT`를 하나로 합쳐 `amount_paid` 합을 가중치로 두고(507만 관계 → 쌍 수), Louvain(`community`)·PageRank(`pagerank`)를 쓴 뒤 지운다(`graph/gds.py`, `make gds`).
계산 속성(GDS·모델이 씀): `Account.community`, `Account.pagerank`, `Account.garg_*`(17개, 허브는 표시만. ADR 0012), `Account.gnn_*`(GraphSAGE 임베딩 32 + 계좌 점수, seed가 다른 GNN 3개분. 둘째·셋째는 이름 끝에 `_s1`·`_s2`. ADR 0013·0031), `Account.score`, `Account.tier`

정식 정의는 `src/aml_kg/graph/ontology/aml-core.ttl`(클래스 8, 관계 6, 한국어 정의문 전부)과 `shapes.ttl`(SHACL 규칙 11개, 적재 관문)이다. 여기 표는 요약이고 테스트가 둘의 일치를 확인한다. RDF에서는 `SENT`가 `Transaction` 노드이고 적재기가 관계로 접는다. 허용값(kind, channel, tier)은 SKOS 개념으로 두어 정의문이 조사 에이전트의 용어집이 된다. 규칙 11(`sh:closed`)이 라벨 등 계약 밖 열의 유입을 막는다.

### 5.4 근거 꾸러미 (에이전트 입력)

```json
{"facts": [
   {"id": "alert:1:A:2022-09-10", "type": "alert", "text": "점수 0.931, 구간 🔴, 모델 xgb_gnn"},
   {"id": "feat:1:A:2022-09-10", "type": "features", "text": "보낸 12건 48,000달러, … 2시간 내 내보낸 비율 0.90"},
   {"id": "tx:10482", "type": "transaction", "text": "09/10 14:02 1:A→1:B 9,800 US Dollar"},
   {"id": "acct:1:B", "type": "account", "text": "은행 1, 주체 individual, pagerank 0.2000"},
   {"id": "sanction:Q1", "type": "sanction_match", "text": "명단 이름 'Jane Doe'(name, Person) 고객 'Jane Doe'와 완전 일치, 생년 일치, 국적 불일치"}
 ],
 "evidence_ids": ["alert:1:A:2022-09-10", "feat:1:A:2022-09-10", "tx:10482", "acct:1:B", "sanction:Q1"]}
```
도구 6개(`get_alert`, `match_patterns`, `get_neighbors`, `check_sanctions`, `run_cypher_readonly`, `save_str_draft`, ADR 0014)가 이 사실을
만든다. id는 `종류:키` 한 문법(`alert`, `feat`, `rule`, `tx`, `acct`, `sanction`, `cypher`, `str`). STR 초안의 모든 문장은 이 `id` 중 하나 이상을
`[id]`로 인용해야 하고, `agent/facts.py`의 검사가 통과한 초안만 `aml.str_drafts`에 `status=draft`로 저장된다.

## 6. 실행 위치

| 어디 | 무엇 |
|---|---|
| Docker (`stream`) | Kafka, Flink JobManager·TaskManager, Lakekeeper(+Postgres), SeaweedFS |
| Docker (`query`) | Trino |
| Docker (`graph`) | Neo4j + GDS |
| Docker (`console`) | Next.js, LangGraph 서버 |
| 맥 네이티브 | llama-server(Metal), 파이썬 스크립트(재생기·적재기·학습), MLflow UI |

메모리 예산과 실측은 `docs/tech-stack.md` 2절과 `docs/runs/`.

## 7. 코드와 단계의 대응

```
src/aml_kg/
  replay/    1  CSV → Kafka
  lake/      2  pyiceberg 읽기·쓰기 (Flink SQL 파일은 infra/flink/jobs)
  kyc/       2  accounts 적재, 합성 KYC
  sanctions/ 2  OpenSanctions 명단·Pairs 적재, 심은 변형
  graph/     4·5 온톨로지(ttl), SHACL, 적재기, GDS 호출
  match/     6  정규화(prep), Splink 모델·설명(model), rapidfuzz 비교군(fuzzy), 정답지 채점(evaluate), CLI
  detect/    7·8 특징 결합, 모델, 구간 경계, 규칙 Cypher 4개(rules.py)
  agent/     9  조사 도구(tools.py), 근거 꾸러미·인용 검사(facts.py), LangGraph 순서도(graph.py), LLM(llm.py), 3중 지표(metrics.py), CLI
  eval/      평가 세트 분할, 지표
infra/       Docker 프로필, Flink SQL
console/     10 Next.js
```

## 8. 현재 상태

| 단계 | 상태 |
|---|---|
| 1 재생 | 재생기 `aml-replay`: CSV 전체를 Timestamp로 정렬해 tx.raw로(맥 508만 건 207초), `--check`/`--limit`/`--resume` (`src/aml_kg/replay/`, `docs/runs/2026-12-10-flink-features-mac.md`) |
| 2 원본 보관 | Flink → Iceberg `aml.transactions` 11열, 체크포인트 복구 확인 (`infra/flink/jobs/02_tx_to_iceberg.sql`, `docs/runs/2026-12-08-flink-iceberg-trino-cloud.md`). Trino 조회 가능 |
| 3 시간 창 특징 | Flink → Kafka `acct.features` 4열, 기대값 점검·TaskManager 재시작 복구 확인, 맥 508만 건 약 60초 (`infra/flink/jobs/03_features.sql`, `docs/runs/2026-12-10-flink-features-mac.md`) |
| 4 그래프 적재 | 두 단계가 공통 루프(`graph/loader.py`: 묶음 → SHACL 프로세스 병렬 → Neo4j MERGE → 위반은 `aml.graph_errors` → 끝 검증 "입력−위반 = Neo4j 수")를 쓴다. `--check`/`--limit`/`--resume`/`--workers`. ① 주체 `aml-graph entities`: 네 표 → 주체 5,000개 묶음 → 규칙 11개 전부. ② 거래 `aml-graph transactions`: `transactions` → tx_id 순 1만 건 묶음 → 거래 규칙(9·11)만(`ontology.shapes_for`) → `(from)-[:SENT{tx_id,…}]->(to)` 관계 하나(tx_id 유일 제약). from/to가 적재된 계좌가 아니면 규칙 9 위반으로 빠진다. 같은 tx_id 행이 여러 번 와도(재생 중복) SENT는 하나 (`docs/runs/2026-12-10-graph-entities-cloud.md`, `…-graph-transactions-cloud.md`) |
| 5~10 | 미구현 |
