# infra/

`docker-compose.yml` 하나에 프로필 5개. 켤 때 `make up P=<프로필>`.

| 프로필 | 서비스 | 단계 |
|---|---|---|
| stream | kafka, flink-jobmanager, flink-taskmanager, lakekeeper(+postgres), seaweedfs | PoC P1 |
| query | trino | PoC P1 |
| graph | neo4j | 2주차 4·5단계 |
| llm | llama-server | PoC P2 |
| console | next.js, langgraph | 2주차 |

## stream 프로필 진행

| 서비스 | 상태 | 비고 |
|---|---|---|
| kafka | ✅ | `apache/kafka:4.3.0`, KRaft 단일 노드. 안쪽 `kafka:9092`, 맥에서 `localhost:9094`. 토픽 `tx.raw`, `acct.features` (파티션 4, 7일 보관) |
| kafka-init | ✅ | `kafka/create_topics.sh`로 토픽 생성 뒤 종료 |
| flink-init | ✅ | jar 5개(Kafka 커넥터 5.0.0-2.1, Iceberg 런타임·AWS 번들 1.11.0, Hadoop client api·runtime 3.4.1)를 볼륨 `flink-jars`에 한 번 내려받음. 이미 있으면 skip |
| flink-jobmanager | ✅ | `flink:2.1.0-scala_2.12-java17`. 웹 UI `http://localhost:8081`. 잡 파일은 `flink/jobs/*.sql`(열은 architecture 5.1 계약). 공통 설정(체크포인트 10초 → `s3://warehouse/flink-checkpoints/`)은 `flink/common.yaml` |
| flink-taskmanager | ✅ | 슬롯 4 (= `tx.raw` 파티션 4) |
| seaweedfs | ✅ | `chrislusf/seaweedfs:4.56` mini 모드(master·volume·filer·S3 한 프로세스). 버킷 `warehouse` 자동 생성. 키·STS는 `seaweedfs/iam.json` |
| postgres | ✅ | `postgres:17-alpine`. Lakekeeper 장부 전용 |
| lakekeeper-migrate | ✅ | 장부 스키마 생성 뒤 종료 |
| lakekeeper | ✅ | `quay.io/lakekeeper/catalog:v0.15.1`. REST 카탈로그 + UI `http://localhost:8181`. 창고 `warehouse` → `s3://warehouse/iceberg/` |
| lakekeeper-init | ✅ | 부트스트랩 + 창고 등록, 저장소 설정 적용(`lakekeeper/storage.json`), 멱등 |

## query 프로필 진행

| 서비스 | 상태 | 비고 |
|---|---|---|
| trino | ✅ | `trinodb/trino:484`. 카탈로그 `lakekeeper`(`trino/lakekeeper.properties`) → Lakekeeper REST → SeaweedFS. stream 프로필이 떠 있어야 한다. 웹 UI `http://localhost:8080` |

## graph 프로필 진행

| 서비스 | 상태 | 비고 |
|---|---|---|
| neo4j | ✅ | `neo4j:5.26.17-community` + GDS 플러그인(시작 때 내려받음, 인터넷 필요). 힙 2g + 페이지 캐시 2g, 한도 4.5g. 브라우저 `http://localhost:7475`(neo4j / `aml-local-only`), 드라이버 `bolt://localhost:7688`. 데이터는 볼륨 `neo4j-data` |

## 포트 (맥 호스트)

| 포트 | 서비스 |
|---|---|
| 9094 | kafka |
| 8081 | flink-jobmanager 웹 UI |
| 8181 | lakekeeper REST + UI |
| 8333 | seaweedfs S3 API |
| 8080 | trino (SQL + 웹 UI) |
| 7475 | neo4j 브라우저(컨테이너 안 7474) |
| 7688 | neo4j bolt(드라이버, 컨테이너 안 7687) |

## 점검 순서

1. `make up P=stream` → `make ps`에서 kafka, flink-jobmanager, flink-taskmanager가 `healthy`.
2. `make kafka-topics` → `acct.features`, `tx.raw`.
3. `make kafka-smoke` → `OK`.
4. `make lake-smoke` → `OK` (Lakekeeper에 `smoke.ping` 테이블을 만들고 SeaweedFS에 메타데이터 파일이 생겼는지).
5. `make lake-ls` → `iceberg/<uuid>/metadata/00000-….metadata.json`.
6. `make flink-job J=02_tx_to_iceberg` → `Job ID: …`. `make flink-jobs`에 `(RUNNING)`. Lakekeeper에 `aml.transactions`(11열)가 생긴다.
7. `make up P=query` → `make ps`에 trino `healthy`. `make kafka-smoke` 3번 → 15초쯤 기다린 뒤 `make tx-count` → `kafka N` = `iceberg N`.
8. `make flink-restart-tm` → 잡이 마지막 체크포인트에서 스스로 이어간다(`make flink-jobs`에 `(RUNNING)`). `make kafka-smoke` 한 번 → `make tx-count` 둘 다 N+1. 중복 확인: `make trino-sql Q="select count(*) - count(distinct tx_id) from transactions"` → `0`.
9. `make flink-job J=03_features` → `Job ID: …`. `make features-smoke` → 표 5줄 전부 기대값과 같고 `OK`. 두 번 돌려도 OK(시각을 매번 뒤로 잡는다).

### 그래프 적재 (graph 프로필, `make kyc` 뒤)

1. `make down P=query` → Trino를 내린다(세 프로필 합계 15.5GB는 맥 한도와 같아서 적재 중에는 둘만 켠다). **stream은 켜져 있어야 한다**(Iceberg 표를 Lakekeeper·SeaweedFS에서 읽는다). 내려가 있으면 `--check`가 `localhost:8181 … Connection refused`로 끝나니 `make up P=stream` 먼저.
2. `make up P=graph` → `make ps`에 neo4j `healthy`(처음은 GDS 플러그인 다운로드로 1~2분).
3. `make graph-check` → 네 표 행 수(맥: accounts 518,581 / customers 166,203 / persons 55,530 / system 4), `neo4j … 접속 OK`, `OK`.
4. `make graph-sample` → 주체 1만 개(묶음 2개)를 끝까지. 끝 검증 표 전부 `OK`, `통과`. **빈 그래프에서** 돌려야 끝 검증이 맞는다(이미 적재된 뒤 표본을 다시 돌리면 Neo4j 수 > 기대로 `미달`이 나오지만 데이터는 정상).
5. `make graph-entities` → 묶음 34개(주체 166,207). 끝 검증 `통과`. 끊겼으면 `make graph-entities R=--resume`. 두 번 돌려도 수가 같다(MERGE).
6. `make graph-count` → 라벨·관계별 수. `Account` = accounts 행 수 − 위반, `AT` = `Account`, `OWNS` = 고객 계좌 수, `REPRESENTS` = `Person`.
7. `make graph-tx-check` → `aml.transactions` 행 수(맥 5,078,365), Neo4j 현재 수, `OK`. 주체(`Account`)가 먼저 들어가 있어야 한다.
8. `make graph-tx-sample` → 거래 10만 건(묶음 10개)을 끝까지. `SENT` 행 `OK`, `통과`. **SENT가 없는 상태에서** 돌린다(이미 적재된 뒤 표본을 돌리면 Neo4j 수 > 기대로 `미달`이 나오지만 데이터는 정상).
9. `make graph-tx` → 묶음 508개, 맥 약 8분(`docs/runs/2026-12-10-graph-transactions-cloud.md`). 끊겼으면 `make graph-tx R=--resume`. 두 번 돌려도 수가 같다(tx_id로 MERGE). 끝 검증 `SENT` = 고유 tx_id 수 − 위반 거래 수(`통과`).
10. 위반이 있으면 `make trino-sql Q="select stage, rule, count(*) from graph_errors group by 1, 2"`(query 프로필 다시 켠 뒤). 거래 위반은 대부분 규칙 9(from/to가 적재된 계좌가 아님). 거래 은행 코드의 앞 0은 적재기가 떼서 계좌 id(`BankID:번호`)와 맞춘다. 위반이 거래 수의 몇 배로 나오고 SENT가 0이면 이 규칙이 깨진 것이다(끝 검증도 기대 0은 `미달`로 본다).
11. `make gds-check` → `gds 2.13.7`, 투영 메모리 상한(맥 107 MiB, SENT를 쌍으로 합치기 전 기준이라 실제는 더 작다), 대상 계좌 수(맥 511,822). `OK`. 상한이 힙 2g에 가까우면 compose의 `NEO4J_server_memory_heap_max__size`를 올린 뒤 `make up P=graph`.
12. `make gds-sample` → 투영(맥: 계좌 511,822, 계좌 쌍 997,552) + 크기 상위 5 커뮤니티·PageRank 상위 5 계좌 표. 속성은 쓰지 않는다(미리 보기).
13. `make gds` → Louvain·PageRank를 쓰고 끝 검증: `대상 계좌 = community 있음 = pagerank 있음`, `통과`(맥 14초, `docs/runs/2026-12-10-gds-mac.md`). 다시 돌리면 덮어쓴다. **거래를 다시 적재했으면 이것도 다시 돌린다.**
14. `make up P=query` 뒤 `make features-check` → 거래 표 행 수·날짜 범위(맥 09-01~09-24)·달러 거래 비율(맥 37%, 금액 열에만 반영)·기존 표. `OK`. Trino가 안 떠 있으면 `make up P=query`.
15. `make features-sample` → 첫 날짜 하루만 만들어 `쓴 행 = 기대(고유 계좌·날짜)`, `null 0`, `통과`. 전체 예상 시간이 찍힌다.
16. `make features` → `aml.account_day_features` 전체(멱등, 매번 덮어씀). 끝 검증 `통과`(맥 934,638행, 4.8초). 거래를 다시 적재했으면 이것도 다시.
17. `make down P=query` → `make up P=graph` → `make detect-check` → 학습/평가 행 수, 라벨 1 수, 특징 열 13, 특징 표에 없는 세탁 사건 수(0이어야 정상). `OK`. Neo4j에 `pagerank`가 없으면 `make gds` 먼저(또는 `G=--no-graph`로 11열만).
18. `make detect-sample` → 앞 10만 행으로 학습·점수(쓰지 않음). `경보 행 = 평가 행`, 점수 0~1, 중요도 상위 5, `통과`.
19. `make detect-xgb` → 전체 학습 → `aml.alerts`(model = xgb_graph, 기준선). 이어서 `make eval-hit A=--model=xgb_graph`로 패턴별 적중률 표. 기본 모델은 27단계의 `xgb_gnn`(ADR 0013). 비교군은 `make detect-xgb G=--no-graph` 뒤 `make eval-hit A=--model=xgb_tabular`. 못 잡은 사건은 `make eval-misses A=--model=xgb_graph`(특징 표 행 0 = 시험지에 없던 사건, ADR 0010 뒤에는 0이어야 정상).
20. `make tiers-fit` → 보정 기간(09-08~11, `--fit`이 보정/확인 세탁 사건 수를 먼저 보여 준다)에서 GREEN·RED를 계산해 미리 보기(구간별 비율, 확인 기간 전부 🟢인 세탁 사건 수). 쓰지 않는다. 출력된 두 값을 `src/aml_kg/detect/tiers.py`의 `BOUNDS`에 적는 것은 코드 수정(PR)이다(ADR 0011).
21. `make tiers` → `BOUNDS`로 `aml.alerts.tier`를 채우고 확인 기간(09-12~, 꼬리의 세탁 사건 72개) 놓침 0을 검증. 끝줄 `통과`. `미달`이면 green을 yellow로 바꿔 쓰고(🟢 꺼짐) 그 숫자를 `docs/runs/`에 적는다. 비교군은 `M=xgb_tabular`.
22. `make garg-check` → 거래 고유 쌍, 허브 제거 뒤 계좌·간선, 제거된 허브 수, **허브에 닿는 세탁 사건 / 전부 허브인 사건**(뒤가 0이어야 정상), Neo4j 접속. `OK`. stream + graph 프로필.
23. `make garg-sample` → 계좌 1만 개 블록 밀도 계산 시간과 전체 예상 시간. `통과`. 그다음 `make garg` → 51만 계좌 계산(1만 개마다 `data/garg/`에 체크포인트, 끊기면 `make garg R=--resume`) → Neo4j `Account.garg_*` 17열(허브는 `garg_is_hub = 1`만). 끝줄 `통과`, 점수 1.0인 계좌 수와 상위 3이 보인다.
24. `make detect-xgb G=--garg` → 29열 모델 `xgb_garg`(허브 계좌는 garg 열이 결측, `garg_is_hub`=1). 이어서 `make eval-hit A=--model=xgb_garg`, `make tiers-fit M=xgb_garg`로 88/113·🟢 57.3%와 비교(채택 규칙은 ADR 0012. 실측 결과 미채택, 비교군).
25. `make gnn-check` → 계좌·간선(양방향), 특징 열 13(계좌 합 10 + 활동 일수 + GDS 2), **학습 기간 라벨 1 계좌 / 손실에서 뺀 계좌(평가 기간 세탁)**, 장치(mps/cpu), 체크포인트 에폭. `OK`. stream + graph 프로필, `gnn` extra 필요(`uv sync --extra gnn`). Makefile이 `OMP_NUM_THREADS=1`을 붙인다(맥에서 torch CPU 병렬이 xgboost의 OpenMP와 충돌해 세그폴트).
26. `make gnn-sample` → 앞 1만 계좌 부분 그래프 1에폭 시간과 고정 에폭(382, ADR 0023)까지 예상. `통과`. 그다음 `make gnn` → 전체 배치 GraphSAGE 학습(에폭마다 `data/gnn/`에 체크포인트, 조기 종료 없이 382에폭 고정·seed 0, 끊기면 `make gnn R=--resume`) → Neo4j `Account.gnn_*` 33열. 끝줄 `통과`, 학습 라벨 1/0의 평균 점수가 보인다(1이 커야 정상).
27. `make detect-xgb G=--gnn` → 45열 모델 `xgb_gnn`. 이어서 `make eval-hit A=--model=xgb_gnn`, `make tiers-fit M=xgb_gnn`으로 88/113·🟢 57.3%와 비교(채택 규칙은 ADR 0012 6항, 적중·🟢 둘 다). 2026-12-22 실측 93/113·🟢 58.0%로 **기본 모델 채택**: `make tiers`·`make eval-hit`·`make eval-misses`의 기본 model이 `xgb_gnn`.
28. `make agent-check A=<계좌> D=<날짜>` → 경보 하나에 조사 도구 4개(경보·규칙 패턴·이웃·제재)를 불러 근거 꾸러미 표. 계좌·날짜는 `make eval-misses` 출력이나 `aml.alerts`에서 하나 고른다(ADR 0014). (MCP 서버는 ADR 0017로 제거).
29. `make llm-serve`(다른 터미널) → `make agent-draft A=<계좌> D=<날짜>` → 순서도 전체. 초안이 보이고 승인 여부를 물으면 y/n. `str:D-… status=approved|rejected`가 나오면 통과(ADR 0015).
30. `make agent-metrics A=<계좌> D=<날짜>` → 검사 없이 초안 1회를 쓰고 STR 3중 지표 표(인용 유효율·증거 지지율, ADR 0009). 지지 안 된 문장은 "근거에 없는 숫자 …"로 위에 찍힌다. 반사실 충실도까지는 `C=-c`(근거 수만큼 재생성, 몇 분). 논문 값 0.98/0.88/0.76과 비교.
    - 20건으로: `make agent-eval-check` → `🔴 10 · 🟡 10` 선택, 띄운 모델 이름, `점검 OK`. `make agent-eval-sample` → 경보 2건을 반사실까지 돌리고 `20건이면 약 N분`. `make agent-eval` → 구간별·전체 3중 지표 표와 `끝 검증: 결과 20줄 / 고른 경보 20건 → OK`. 끊기면 `make agent-eval R=--resume`. 결과는 `data/agent/str_metrics/<띄운 모델>.jsonl`(커밋하지 않음). `make llm-serve`와 graph·stream 프로필이 떠 있어야 한다.
    - 모델 바꾸기(ADR 0033, 기본은 Gemma 4 12B): llm-serve를 Ctrl+C로 끄고 `make llm-serve LLM_MODEL=<저장소:Q4_K_M>`로 다른 모델을 띄운 뒤 같은 세 명령. 같은 모델을 한 번 더 재려면 `make agent-eval T=r2`. `make agent-eval-compare` → 모델마다 한 줄인 표와 `같은 경보를 쟀나: OK`. 채점 코드를 고친 뒤에는 `make agent-eval-rescore` → 파일마다 `N줄 바뀜`과 걸린 문장, 같은 비교표(저장된 초안으로 다시 세므로 모델을 띄우지 않아도 되고 몇 초).
31. `make rules-check` → 평가 기간 간선 수, `OK`. `make rules-sample` → 계좌 1만 개로 규칙 4개(CYCLE·FAN_OUT·FAN_IN·GATHER_SCATTER)의 건수·초. CYCLE이 몇 분을 넘기면 알려 준다. 그다음 `make rules`(CYCLE은 계좌 1만 개 구간 43개, 진행바; 끊기면 `make rules R=--resume`) → `aml.alerts` model=rules, 이어서 `make eval-hit A=--model=rules`로 패턴별 표(ADR 0016). stream + graph.
32. `make match-check` → 고객·제재 이름 수, 정규화 예 3줄, `OK`. `make match-sample` → 고객 1만 명으로 Splink 학습·예측, 끝 검증 표에 "전체 예상(분)". 그다음 `make match` → `aml.name_matches`(쌍 수·매치 고객 수·경계 구간 수) + `data/match/model.json`, 이어서 `make match-eval`로 심은 300명 재현율·Pairs 표본 정밀도·재현율 표(rapidfuzz vs Splink, ADR 0019). stream.
33. (ADR 0020, 가중치 학습 실험) `make match-learn` → Pairs 학습 표본 2만 쌍의 양성 쌍에서 센 m을 설계값과 나란히 보여 주고 `OK data/match/m.json`. `make match-learned` → 학습값으로 `aml.name_matches`를 다시 만든다(끝 검증 표, `통과`). `make match-eval`로 채점. 설계값으로 되돌리려면 `make match`. stream.
34. XGBoost 설정 고르기(ADR 0021, stream + graph 프로필): `make detect-tune-check` → 검증 시작 날짜 후보별 학습/검증 사건 수와 `← 선택`, 행·라벨 1·검증 예산, `OK`(쓰지 않음). `make detect-tune-sample` → 학습 행 10분의 1·설정 3개로 끝까지 돌려 `검증 결과` 표와 `전체 예상 약 N분`. `make detect-tune` → 설정 13개(격자 12 + 지금) 표, `통과`. 고른 설정이 있으면 `data/detect/params.json`에 적힌다(없으면 "설정 유지"로 끝). 끊기면 `make detect-tune R=--resume`. 이어서 `make detect-xgb G="--gnn --tuned"` → `make eval-hit A=--model=xgb_gnn_tuned` → `make tiers-fit M=xgb_gnn_tuned`으로 93/113·🟢 58.0%와 비교(채택 규칙은 ADR 0021 6항). 평가 기간은 고르는 데 쓰지 않는다.
35. 🟢 판단을 두 모델로(ADR 0022, stream 프로필): `make tiers-fit` → `🟢 판단` 줄이 `xgb_gnn·xgb_graph 중 높은 점수`, GREEN 0.4313, 🟢 76.1%(쓰지 않음). `make tiers` → `aml.alerts.tier`를 다시 채우고 확인 기간 놓침 0, 끝줄 `통과`. 기준선 경보(`xgb_graph`)가 없으면 `make detect-xgb` 먼저. 다른 모델(`M=xgb_graph` 등)은 전과 같이 자기 점수로 판단한다.
36. GNN을 멈출 에폭 세기(ADR 0023, stream + graph 프로필): `make gnn-stop-check` → 검증 시작 날짜, 세탁 계좌·라벨 0 계좌의 학습/검증 수, `OK`. `make gnn-stop-sample` → seed 1개·5에폭 곡선 표와 `통과 전체 예상 약 N분`. `make gnn-stop`(seed 5개 × 1,000에폭, 약 30분) → `에폭별 검증 AP` 표(`← 선택`이 고른 에폭)와 `고르기` 표(지금 규칙이 고르는 에폭과 비교), 끝줄 `통과`. `data/gnn/stop.jsonl`·`stop.json`만 쓰고 Neo4j·경보 표는 그대로다. 끊기면 `make gnn-stop R=--resume`(끝난 seed는 건너뜀).
37. 고른 에폭 채점(ADR 0023 6항, stream + graph 프로필, 36번 뒤): `make gnn-stop-eval-check` → `검증으로 고른 에폭`과 지금 `xgb_gnn`을 같은 채점기로 다시 채점한 값(`93/113 / 76.1%`, 기록과 같아야 함), `OK`. `make gnn-stop-eval-sample` → seed 1개·5에폭·학습 행 10분의 1로 끝까지, `통과 전체 예상 약 N분`(쓰지 않음). `make gnn-stop-eval` → seed 5개를 고른 에폭 고정으로 다시 학습해 `평가 기간 채점` 표(지금 모델, 후보 seed 0, seed 1~4의 적중·🟢), 범위 한 줄, 채택 조건 통과/미달 한 줄, 끝줄 `통과`. 쓰는 것은 `aml.alerts`의 `xgb_gnn_stop` 행과 `data/gnn/stop/`뿐이고 Neo4j `gnn_*`·`xgb_gnn` 경보는 그대로다. 끊기면 `make gnn-stop-eval R=--resume`.
38. 🟢 경계의 여유 세기(ADR 0024, stream 프로필): `make tiers-fit` → 구간 표 끝에 `보정 기간 바닥 사건 3개(번호 점수)`, `지금 여유 / 센 여유(1 - 최저/둘째, ADR 0024)`, `센 여유로 GREEN(🟢 비율) / 확인 기간 놓침` 세 줄. 미리 보기라 쓰지 않는다. 다른 모델은 `make tiers-fit M=xgb_graph`. 센 값으로 MARGIN을 0.20으로 바꾼 뒤(ADR 0024 덧붙임)에는 `make tiers` → `GREEN / RED` `0.3834 / 0.9674`, 🟢 약 72.9%, 확인 기간 놓침 0개, `통과`.
39. 되돌아온 돈 열(ADR 0025, query → graph 프로필): `make up P=query` → `make features-check` → `make features-sample` → `make features` → 끝 검증에 `되돌아온 돈이 있는 행`, `통과`. `make trino-sql Q="select count(*) from account_day_features where roundtrip_gap_h >= 0 and day < date '2022-09-08'"` → 2,909. `make down P=query` → `make up P=graph` → `make detect-xgb` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`. `make gnn`은 다시 돌리지 않는다. 채택 규칙은 ADR 0025. 실측(12-30, 채택): 적중 106/113, GREEN 0.4467, 🟢 77.4%, 놓침 0. 이어서 `make tiers` → 끝줄 `통과`.
40. 외화 금액 환산(ADR 0026, query → graph 프로필): `make up P=query` → `make features-check`(`환율표에 있는 통화` 97%) → `make features-sample` → `make features` → `통과`. `make down P=query` → `make up P=graph` → `make detect-xgb` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`. `make gnn`은 1단계에서 돌리지 않는다. 채택 규칙은 ADR 0026: 놓침 0건이 필수, 적중·🟢은 기록만. 이어서 2단계: `cp -r data/gnn data/gnn-before-fx` → `make gnn-check` → `make gnn-sample` → `make gnn` → `make detect-xgb G=--gnn`. 실측(12-30, 채택): 적중 106/113, 41번 뒤 GREEN 0.4910, 🟢 84.9%, 놓침 0.
41. 놓침 검사 바꾸기(ADR 0027, graph 프로필): `make tiers-fit` → `세탁 사건(보정 기간 / 확인: 그 뒤에 시작)` 줄의 뒤 숫자가 44, `확인 사건 중 전부 green인 사건` 0개면 끝줄 `통과`. 보정 09-08~09, 확인 09-10~. 20·21번의 09-11·09-12는 처음 값이다. 실측(12-30): 169 / 44, 놓침 0, 통과. 이어서 `make tiers` → 끝줄 `통과`.
42. 비트코인 금액 환산(ADR 0028, query → graph 프로필): `make features-check` → `make features-sample` → `make features` → `make detect-xgb` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`(옛 GNN). 이어서 `cp -r data/gnn data/gnn-before-btc` → `make gnn-check` → `make gnn-sample` → `make gnn` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`. 필수는 확인 사건 놓침 0건, 적중·🟢은 기록만.
43. 학습 입력 순서 고정(ADR 0029, graph 프로필): `make gnn` → `make detect-xgb` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`을 **두 번** 돌려 적중·GREEN / RED·🟢·놓침이 같으면 통과. 실측(12-30, 통과): 적중 108/113, GREEN / RED 0.6429 / 0.9712, 🟢 91.3%, 놓침 0. 이어서 `make tiers` → 끝줄 `통과`.
44. seed 5개 평균(ADR 0030, graph 프로필): `make detect-check` → 사전 점검 표에 `평균하는 모델 수(XGBoost seed × GNN seed)` `5 × 1`, `OK`. `make detect-sample` → `통과`. `make detect-xgb` → `make detect-xgb G=--gnn` → `make eval-hit` → `make tiers-fit`. 확인 사건 놓침 0건이 필수, 🟢 87.3~89.7%·적중 104~105 안이면 채택. `make gnn`은 다시 돌리지 않는다. 이어서 `make detect-xgb G=--no-graph` → `make detect-xgb G=--garg` → `make tiers-fit M=xgb_graph`(`xgb_tabular`, `xgb_garg`도) → BOUNDS를 적은 뒤 `make tiers`. 실측(12-30, 채택): 적중 104/113, GREEN / RED 0.5786 / 0.9650, 🟢 89.4%, 놓침 0. 학습은 모델당 4~5분.
45. GNN 3개 평균(ADR 0031, graph 프로필): `make gnn-check` → `학습할 GNN 수` 3, `OK`. `make gnn-sample` → `382에폭 × GNN 3개 예상` N분, `통과`. `make gnn` → seed 0~2를 차례로 학습해 Neo4j `Account.gnn_*`(seed 0), `gnn_*_s1`, `gnn_*_s2`에 쓴다. 끝 검증에 seed별 평균 점수 세 줄, `통과`(끊기면 `make gnn R=--resume`). `make detect-check G=--gnn` → `특징 열` 46, `평균하는 모델 수` `5 × 3`, `OK`. `make detect-xgb G=--gnn` → GNN seed마다 XGBoost 5개(모두 15개)를 학습해 점수를 평균, `통과`. 이어서 `make eval-hit` → `make tiers-fit`. 채택 기준(결과 전에 고정): 확인 사건 놓침 0건, 🟢 80.1~80.3%, 적중 104~106. 2026-12-31 실측: 놓침 0, 🟢 80.2%, 적중 104로 **채택**, `make detect-xgb G=--gnn` 774초. BOUNDS를 적은 뒤 `make tiers` → GREEN / RED 0.3937 / 0.9520, 끝줄 `통과`.
46. GREEN을 사건 전체 경보로(ADR 0032, graph 프로필): 다시 학습하지 않는다. `make tiers-fit` → `GREEN / RED` 약 `0.6432 / 0.9520`, 🟢 약 92.4%, `확인 사건 중 전부 🟢` 0개, `통과`. 채택 규칙(결과 전에 고정): 놓침 0건이면 채택, 1건이라도 있으면 되돌린다. 이어서 `make tiers-fit M=xgb_graph`(`xgb_tabular`, `xgb_garg`도) → BOUNDS를 적은 뒤 `make tiers`. 2026-12-31 실측: 놓침 0, GREEN / RED 0.6432 / 0.9520, 🟢 92.4%로 **채택**(`docs/runs/2026-12-31-calib-whole-event-mac.md`).

### 알아둘 것

- Iceberg 커밋은 체크포인트 때만(10초) 일어난다. 그 전에는 Parquet 파일만 생기고 Trino에는 안 보인다.
- 잡은 Flink를 내리면 사라진다(HA 없음). `make up` 뒤 6번·9번을 다시 한다. 같은 잡을 두 번 제출하면 둘 다 돌아 acct.features에 중복이 생긴다(`make flink-jobs`로 확인, `bin/flink cancel <id>`). 02 잡은 Kafka 그룹 오프셋(`flink-iceberg`, 체크포인트 때 커밋)에서 이어 읽어 중복이 안 생긴다.
- 03 잡의 창 결과는 워터마크(가장 늦은 ts - 1시간, 파티션 4개 중 가장 느린 것)가 그 거래의 ts를 지나야 나온다. 재생이 끝난 뒤 마지막 1시간쯤의 특징은 다음 거래가 올 때까지 안 나온다. 워터마크보다 1시간 이상 이른 거래는 버려지므로 tx.raw는 시간순이어야 한다(재생기가 정렬해 보낸다).
- 03 잡을 처음 제출하면 tx.raw를 처음부터 다 읽는다(맥 508만 건은 몇 분). 다 읽었는지는 `docker exec aml-kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 --describe --group flink-features`의 LAG 네 줄이 0인지로 본다(`no active members`는 정상). 그 뒤 smoke.
- tx.raw를 처음부터 다시 채워야 하면(순서가 틀린 재생 등): 잡 cancel → 그룹 삭제(`kafka-consumer-groups.sh … --delete --group flink-iceberg --group flink-features`) → 토픽 삭제(`kafka-topics.sh … --delete --topic tx.raw`, acct.features도) → `make up P=stream`(kafka-init이 다시 만든다) → Trino `delete from transactions` → 재생 → 6번·9번. 볼륨은 그대로라 다른 표는 남는다.
- TaskManager 메모리는 봉투별로 나뉘고(힙·관리·네트워크·JVM) 03 잡의 24시간 OVER 창 상태는 **힙**에 쌓인다. 거래 한 건이 다리 두 줄이 되어 24시간 분량 약 56만 줄이 늘 살아 있으므로 `taskmanager.memory.process.size`는 3584m(관리 메모리 128m, 힙 약 2.4GB). 1536m(힙 약 430MB)에서는 정렬된 tx.raw 전체를 넣자 `OutOfMemoryError: Java heap space`로 TaskManager가 죽었다(`docs/runs/2026-12-10-flink-features-mac.md`). `make ps`에 컨테이너가 없고 `make flink-jobs`가 RESTARTING이면 어느 서비스가 죽은 것이다.
- 메모리 한도(`mem_limit`) 합계는 약 15.5GB(stream 7 + query 4 + graph 4.5), 기준은 맥 Docker Desktop 15.6GB(compose 맨 위 주석). 세 프로필을 동시에 켜지 않는다: 그래프 적재 중에는 `make down P=query`. 상시 서비스는 `restart: unless-stopped`라 죽으면 다시 올라온다. 어떤 컨테이너가 죽었는지는 `docker inspect aml-<이름> --format '{{.State.ExitCode}} {{.State.OOMKilled}}'`(137·true = 메모리 한도 초과, 239 = Flink 자체 종료·힙 부족).
- SeaweedFS가 죽어 있으면 Flink 로그에 `Connect to seaweedfs:8333 [seaweedfs/127.0.0.1] … Connection refused`가 나온다. 컨테이너가 없으면 Docker DNS가 맥 `/etc/hosts`의 `127.0.0.1 seaweedfs` 줄로 넘기기 때문이지 Flink 설정 문제가 아니다. 03 잡은 체크포인트마다 상태 전체(수십~수백 MB)를 쓰므로 간격을 60초로 둔다(`03_features.sql` 맨 위 SET).
- 체크포인트 실패로 잡이 재시도하면 커밋 안 된 Parquet 파일이 창고에 남을 수 있다(고아 파일). 테이블 건수에는 영향 없고, 정리는 나중에 Trino `remove_orphan_files`.
- Flink DDL은 숨은 파티션(`days(ts)`, Trino 표기 `day(ts)`)을 못 만든다. 테이블이 생긴 뒤 `make partition` 한 번(파티션 설정 + 기존 파일 날짜별 재작성, 508만 건 1~2분). **돌고 있는 잡은 옛 규격으로 계속 쓰므로** 그 뒤 `bin/flink cancel <id>`와 6번(재제출)을 한다. `make partitions`로 날짜별 건수(합 = `make tx-count`)를 확인한다(`docs/runs/2026-12-08-partition-days-cloud.md`).
- `make tx-count`의 `kafka`는 토픽의 모든 메시지 수, `iceberg`는 계약에 맞는 행 수다. 계약에 안 맞는 메시지(필드 누락·타입 불일치)는 잡을 멈추지 않고 버려지므로 그만큼 차이가 난다.
- Flink·Trino가 창고에 쓸 때 쓰는 S3 임시 자격증명(STS 토큰)은 **12시간**(`lakekeeper/storage.json`의 `sts-token-validity-seconds`, SeaweedFS 최대) 뒤 만료되고 Flink는 갱신하지 못한다. 잡이 12시간 넘게 돌면 `S3Exception … access key ID … does not exist` 로 재시작을 반복하므로 `bin/flink cancel <id>` 뒤 6번(재제출). 데이터·오프셋은 보존된다(`docs/runs/2026-12-08-replayer-cloud.md`).
- Neo4j의 GDS 플러그인은 컨테이너가 처음 뜰 때 `graphdatascience.ninja`에서 내려받는다. 막힌 네트워크(클라우드 컨테이너)에서는 로그에 `could not query … versions.json`이 찍히고 플러그인 없이 뜬다. 적재(4단계)는 플러그인 없이도 되고, 5단계(GDS)만 영향받는다.
- Neo4j 그래프를 비우려면(표본 재실행 등) `docker exec aml-neo4j cypher-shell -u neo4j -p aml-local-only "MATCH (n) CALL { WITH n DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS"`. 거래(SENT)만 지우려면 `"MATCH ()-[s:SENT]->() CALL { WITH s DELETE s } IN TRANSACTIONS OF 10000 ROWS"`. 볼륨 삭제는 `make nuke`(전체).
- 스키마를 바꿀 때는 Trino에서 `drop table transactions` 뒤 잡을 다시 제출한다(CREATE IF NOT EXISTS는 기존 테이블을 두기 때문).
- 맥에서 파이썬이 창고에 직접 쓰거나 읽을 때(`make labels`, 앞으로 Splink·평가 코드)는 `/etc/hosts`에 `127.0.0.1 seaweedfs` 한 줄이 필요하다. Lakekeeper가 내려주는 S3 주소가 컨테이너 이름(`seaweedfs:8333`)이고 pyiceberg는 그 주소를 내 설정보다 우선 쓰기 때문이다. `sudo sh -c 'echo "127.0.0.1 seaweedfs" >> /etc/hosts'` 한 번.
- `eval` 네임스페이스(`tx_labels`, `patterns`)는 Flink가 아니라 `make labels`(pyiceberg)가 만들고 매번 덮어쓴다. 스키마를 바꾸면 Trino에서 `drop table eval.tx_labels` 뒤 다시 `make labels`.

## 창고 접속 정보 (로컬 전용, 비밀 아님)

| 무엇 | 값 |
|---|---|
| S3 endpoint (컨테이너 안) | `http://seaweedfs:8333` |
| S3 endpoint (맥) | `http://localhost:8333` |
| access key / secret | `aml-access` / `aml-secret-local-only` (`seaweedfs/iam.json`) |
| 버킷 / 창고 경로 | `warehouse` / `s3://warehouse/iceberg/` |
| Lakekeeper 카탈로그 URI | `http://lakekeeper:8181/catalog` (맥: `http://localhost:8181/catalog`), warehouse `warehouse` |

Flink·Trino는 Iceberg 파일을 쓸 때 Lakekeeper에서 단기 자격증명(STS)을 받는다. 원격 서명(remote signing)은 SeaweedFS에서 안전하지 않아 껐다(Lakekeeper 문서). Flink 체크포인트 파일만 위의 고정 키로 직접 쓴다(`flink/common.yaml`). presto S3 클라이언트가 PUT에 ACL을 붙이므로 `iam.json`의 `aml`에 `WriteAcp`가 필요하다.
