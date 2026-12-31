# 자주 치는 명령을 짧게. 민규가 VS Code 터미널(macOS)에서 친다. Claude도 verify를 돌린다.
# 프로필: stream / query / graph / llm / console  (docs/tech-stack.md 2절)

COMPOSE := docker compose -f infra/docker-compose.yml
ALL := --profile stream --profile query --profile graph --profile console
CSV ?= data/raw/ibm-aml/HI-Small_Trans.csv
ACCOUNTS ?= data/raw/ibm-aml/HI-Small_accounts.csv
SANCTIONS ?= data/raw/opensanctions/sanctions.ftm.json
PAIRS ?= data/raw/opensanctions-pairs/pairs.json.gz
SNAPSHOT ?= 20261209194705-dvx
PATTERNS ?= data/raw/ibm-aml/HI-Small_Patterns.txt

.PHONY: help check up down nuke ps logs mem lint test verify kafka-topics kafka-smoke flink-job flink-jobs flink-restart-tm features-smoke features-count replay-check replay-sample replay labels-check labels eval-count lake-smoke lake-ls trino trino-sql tx-count partition partitions llm-serve llm-probe ontology-check eval-split eval-hit eval-misses kyc-check kyc kyc-count sanctions-check sanctions plant-check plant sanctions-count graph-check graph-sample graph-entities graph-tx-check graph-tx-sample graph-tx graph-count gds-check gds-sample gds features-check features-sample features detect-check detect-sample detect-xgb detect-tune-check detect-tune-sample detect-tune tiers-fit tiers garg-check garg-sample garg gnn-check gnn-sample gnn gnn-stop-check gnn-stop-sample gnn-stop gnn-stop-eval-check gnn-stop-eval-sample gnn-stop-eval rules-check rules-sample rules match-check match-sample match match-learn match-learned match-eval agent-check agent-cypher agent-draft agent-metrics agent-eval-check agent-eval-sample agent-eval agent-eval-compare agent-eval-rescore

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-16s %s\n", $$1, $$2}'

check: ## 로컬 준비물 확인 (docker, uv, python, node, GPU)
	@bash scripts/check_env.sh

up: ## 프로필 켜기. 예: make up P=stream
	$(COMPOSE) --profile $(P) up -d

down: ## 끄기 (볼륨은 유지). 예: make down P=query — P 없으면 전부
	$(COMPOSE) $(if $(P),--profile $(P),$(ALL)) down

nuke: ## 전부 끄고 볼륨까지 삭제 (데이터 사라짐, 확인 문구 있음)
	@read -p "볼륨까지 지웁니다. 계속하려면 yes: " a && [ "$$a" = "yes" ] && $(COMPOSE) $(ALL) down -v

ps: ## 켜진 서비스
	$(COMPOSE) ps

logs: ## 로그 따라가기. 예: make logs S=flink-jobmanager
	$(COMPOSE) logs -f $(S)

mem: ## 컨테이너별 메모리 (PoC P3 실측용)
	docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}"

lint: ## ruff 검사·포맷 확인
	uv run ruff check src scripts tests
	uv run ruff format --check src scripts tests

test: ## 단위 테스트 (외부 서비스 필요한 것은 제외)
	uv run --extra agent --extra graph --extra match pytest -q -m "not integration"

verify: lint test ## 커밋 전 전체 검증 (lint + test + compose 문법)
	@if [ -f infra/docker-compose.yml ]; then $(COMPOSE) $(ALL) config -q && echo "compose OK"; fi
	@echo "verify OK"

kafka-topics: ## Kafka 토픽 목록
	docker exec aml-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9092 --list

kafka-smoke: ## Kafka 송수신 점검 (메시지 1건 보내고 읽기)
	uv run python scripts/kafka_smoke.py

flink-job: ## Flink SQL 잡 제출. 예: make flink-job J=02_tx_to_iceberg
	docker exec aml-flink-jobmanager bin/sql-client.sh -f /jobs/$(J).sql

flink-jobs: ## 돌고 있는 Flink 잡 목록
	docker exec aml-flink-jobmanager bin/flink list

flink-restart-tm: ## 작업자만 재시작 (체크포인트 복구 시험: 잡이 마지막 체크포인트에서 이어가야 함)
	$(COMPOSE) restart flink-taskmanager

features-smoke: ## 03 잡 점검: 알려진 거래 7건을 보내고 acct.features 5줄이 기대값과 같은지 (OK가 정상)
	uv run python scripts/features_smoke.py

features-count: ## acct.features 메시지 총수 (tx.raw의 달러 거래 쪽 수와 비슷해야 함)
	@docker exec aml-kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server kafka:9092 --topic acct.features | awk -F: '{s+=$$3} END {print s}'

replay-check: ## 재생기: CSV 형식만 확인 (보내지 않음). 예: make replay-check CSV=경로
	uv run aml-replay $(CSV) --check

replay-sample: ## 재생기: 앞 1만 건만 tx.raw로 보내기 (본 실행 전 표본)
	uv run aml-replay $(CSV) --limit 10000

replay: ## 재생기: CSV 전체를 tx.raw로 보내기. 끊겼으면 make replay R=--resume
	uv run aml-replay $(CSV) $(R)

labels-check: ## 라벨 적재기: Trans 머리글·Patterns 파일만 읽어 확인 (쓰지 않음)
	uv run aml-labels $(CSV) $(PATTERNS) --check

labels: ## 라벨 적재기: eval.tx_labels(전 거래)·eval.patterns(사건) 덮어쓰기. 맥은 /etc/hosts에 seaweedfs 필요
	uv run aml-labels $(CSV) $(PATTERNS)

kyc-check: ## KYC 적재기: accounts 앞 1,000행 유형별 수와 합성 표본 5명 (쓰지 않음)
	uv run aml-kyc $(ACCOUNTS) --check

kyc: ## KYC 적재기: aml.accounts(원본)·kyc_customers·kyc_persons·kyc_system_entities(합성) 덮어쓰기
	uv run aml-kyc $(ACCOUNTS)

kyc-count: ## kyc 표 점검. 마지막 줄(거래 계좌 / accounts에 있는 수)이 같아야 정상
	@echo "accounts         $$($(MAKE) -s trino-sql Q='select count(*) from accounts')"
	@echo "customers        $$($(MAKE) -s trino-sql Q='select count(*) from kyc_customers')"
	@echo "persons          $$($(MAKE) -s trino-sql Q='select count(*) from kyc_persons')"
	@echo "system_entities  $$($(MAKE) -s trino-sql Q='select count(*) from kyc_system_entities')"
	@echo "tx accounts / in accounts  $$(docker exec -i aml-trino trino --catalog lakekeeper --schema aml --output-format TSV < infra/trino/kyc_join.sql)"

sanctions-check: ## 제재 적재기: 명단 앞 1만 줄·Pairs 앞 1,000쌍만 읽어 확인 (쓰지 않음)
	uv run aml-sanctions load $(SANCTIONS) $(PAIRS) --snapshot $(SNAPSHOT) --check

sanctions: ## 제재 적재기: aml.sanctions·sanction_names, eval.sanction_pairs 덮어쓰기 (몇 분)
	uv run aml-sanctions load $(SANCTIONS) $(PAIRS) --snapshot $(SNAPSHOT)

plant-check: ## 심은 변형: 고객 5명의 전·후 이름 미리보기 (쓰지 않음)
	uv run aml-sanctions plant --check

plant: ## 심은 변형: kyc_customers 300명 이름 교체 + eval.planted_matches. make kyc 뒤에
	uv run aml-sanctions plant

sanctions-count: ## 제재 표 점검: 세 표 건수와 심은 고객 이름이 실제로 바뀌었는지 (같아야 정상)
	@echo "sanctions        $$($(MAKE) -s trino-sql Q='select count(*) from sanctions')"
	@echo "sanction_names   $$($(MAKE) -s trino-sql Q='select count(*) from sanction_names')"
	@echo "sanction_pairs   $$($(MAKE) -s trino-sql Q='select count(*) from eval.sanction_pairs')"
	@echo "planted / applied  $$(docker exec -i aml-trino trino --catalog lakekeeper --schema aml --output-format TSV < infra/trino/planted_check.sql)"

ontology-check: ## 온톨로지·SHACL 규칙 테스트만 (문법, 5.3 표 일치, 합성 표본 통과/위반)
	uv run --extra graph pytest -q tests/test_ontology.py

graph-check: ## 그래프 적재기 사전 점검: 창고 네 표 행 수·Neo4j 접속·디스크 (쓰지 않음). graph 프로필 필요
	uv run --extra graph aml-graph entities --check

graph-sample: ## 그래프 적재기 표본: 주체 1만 개를 끝까지(검사 → MERGE → 끝 검증). 빈 그래프에서 돌린다
	uv run --extra graph aml-graph entities --limit 10000

graph-entities: ## 그래프 적재기 본 실행: 은행·계좌·고객·특수주체·대표자 전부. 끊겼으면 make graph-entities R=--resume
	uv run --extra graph aml-graph entities $(R)

graph-tx-check: ## 거래 적재기 사전 점검: transactions 행 수·Neo4j 접속·현재 노드/관계 수 (쓰지 않음)
	uv run --extra graph aml-graph transactions --check

graph-tx-sample: ## 거래 적재기 표본: 거래 10만 건을 끝까지(검사 → SENT MERGE → 끝 검증). SENT가 없는 상태에서 돌린다
	uv run --extra graph aml-graph transactions --limit 100000

graph-tx: ## 거래 적재기 본 실행: 508만 건 → SENT 관계. 끊겼으면 make graph-tx R=--resume
	uv run --extra graph aml-graph transactions $(R)

gds-check: ## GDS 사전 점검: 플러그인 버전·투영 메모리 상한·대상 계좌 수 (쓰지 않음)
	uv run --extra graph aml-graph gds --check

gds-sample: ## GDS 미리 보기: 투영 + 크기 상위 5 커뮤니티·PageRank 상위 5 계좌 (쓰지 않음, 맥 약 10초)
	uv run --extra graph aml-graph gds --sample

gds: ## GDS 본 실행: Louvain → Account.community, PageRank → Account.pagerank. 거래 적재 뒤
	uv run --extra graph aml-graph gds

features-check: ## 특징 표 사전 점검: 거래 표 행 수·날짜·금액 열에 드는 비율·기존 표 (쓰지 않음). query 프로필 필요
	uv run --extra lake aml-features build --check

features-sample: ## 특징 표 표본: 첫 날짜 하루만 만들어 끝 검증·전체 예상 시간
	uv run --extra lake aml-features build --sample

features: ## 특징 표 본 실행: aml.account_day_features 전체를 Trino로 다시 만든다(멱등)
	uv run --extra lake aml-features build

detect-check: ## XGBoost 입력 점검: 특징 표 행·라벨 1 수·Neo4j 속성 (쓰지 않음). stream + graph 프로필
	uv run --extra ml --extra graph aml-detect xgb --check $(G)

detect-sample: ## XGBoost 표본: 앞 10만 행으로 학습·점수까지, alerts에는 쓰지 않음
	uv run --extra ml --extra graph aml-detect xgb --sample $(G)

detect-xgb: ## XGBoost 본 실행 → aml.alerts. 기준선 xgb_graph, 기본 모델은 G=--gnn(xgb_gnn). 10열만: G=--no-graph, GARG: G=--garg
	uv run --extra ml --extra graph aml-detect xgb $(G)

detect-tune-check: ## XGBoost 설정 고르기 사전 점검: 검증 시작 날짜 후보별 사건 수·예산 (쓰지 않음, ADR 0021)
	uv run --extra ml --extra graph aml-detect tune --check

detect-tune-sample: ## 설정 고르기 표본: 학습 행 10분의 1·설정 3개로 끝까지, 전체 예상 시간
	uv run --extra ml --extra graph aml-detect tune --sample

detect-tune: ## 설정 격자 12개 + 지금 설정을 검증 구간에서 비교 → data/detect/params.json. 끊기면 R=--resume
	uv run --extra ml --extra graph aml-detect tune $(R)

garg-check: ## GARG 사전 점검: 거래 쌍·허브 제거 수·허브에 닿는 세탁 사건·체크포인트 (쓰지 않음). stream + graph
	uv run --extra ml --extra graph aml-detect garg --check

garg-sample: ## GARG 표본: 계좌 1만 개 블록 밀도 계산 시간으로 전체 예상 (쓰지 않음)
	uv run --extra ml --extra graph aml-detect garg --sample

garg: ## GARG 본 실행 → Neo4j Account.garg_* 17열 (ADR 0012). 끊기면 make garg R=--resume
	uv run --extra ml --extra graph aml-detect garg $(R)

# OMP_NUM_THREADS=1: 맥에서 torch CPU 병렬이 xgboost·sklearn의 OpenMP와 충돌해 세그폴트. 학습은 mps라 영향 적음.
GNN_RUN = OMP_NUM_THREADS=1 PYTORCH_ENABLE_MPS_FALLBACK=1 uv run --extra ml --extra graph --extra gnn aml-detect gnn
gnn-check: ## GNN 사전 점검: 계좌·간선·특징 열·라벨 계좌·장치(mps/cpu)·체크포인트 (쓰지 않음). stream + graph
	$(GNN_RUN) --check

gnn-sample: ## GNN 표본: 계좌 1만 개 부분 그래프 1에폭 시간으로 전체 예상 (쓰지 않음)
	$(GNN_RUN) --sample

gnn: ## GNN 본 실행(seed 0~2 세 개, ADR 0031) → Neo4j Account.gnn_* 33열 × 3 (ADR 0013). 끊기면 make gnn R=--resume
	$(GNN_RUN) $(R)

gnn-stop-check: ## GNN 멈출 에폭 세기 사전 점검: 검증 시작 날짜, 학습/검증 세탁 계좌 수 (쓰지 않음, ADR 0023)
	$(GNN_RUN)-stop --check

gnn-stop-sample: ## 멈출 에폭 세기 표본: seed 1개·5에폭으로 끝까지, 전체 예상 시간
	$(GNN_RUN)-stop --sample

gnn-stop: ## seed 5개 × 1,000에폭 검증 AP 곡선(약 30분) → data/gnn/stop.json (Neo4j·경보 표는 그대로). 끊기면 R=--resume
	$(GNN_RUN)-stop $(R)

gnn-stop-eval-check: ## 고른 에폭 채점 사전 점검: stop.json의 에폭, 지금 xgb_gnn을 같은 채점기로 다시 채점(93/113·76.1%여야 함)
	$(GNN_RUN)-stop-eval --check

gnn-stop-eval-sample: ## 채점 표본: seed 1개·5에폭·학습 행 10분의 1로 끝까지 (쓰지 않음), 전체 예상 시간
	$(GNN_RUN)-stop-eval --sample

gnn-stop-eval: ## 고른 에폭 고정으로 seed 5개 다시 학습 → 평가 기간 적중·🟢 (ADR 0023 6항). 후보만 xgb_gnn_stop으로 씀. 끊기면 R=--resume
	$(GNN_RUN)-stop-eval $(R)

rules-check: ## 규칙 Cypher 사전 점검: 평가 기간 간선 수 (쓰지 않음). stream + graph
	uv run --extra ml --extra graph aml-detect rules --check

rules-sample: ## 규칙 Cypher 표본: 계좌 1만 개로 규칙별 시간·적중 수 (쓰지 않음)
	uv run --extra ml --extra graph aml-detect rules --sample

rules: ## 규칙 Cypher 4개 본 실행 → aml.alerts model=rules (ADR 0016). 끊기면 make rules R=--resume
	uv run --extra ml --extra graph aml-detect rules $(R)

MATCH_RUN = uv run --extra match aml-match

match-check: ## 제재 매칭 사전 점검: 고객·제재 이름 수, 정규화 예 (쓰지 않음). stream 프로필
	$(MATCH_RUN) run --check

match-sample: ## 제재 매칭 표본: 고객 1만 명으로 Splink 학습·예측, 전체 예상 시간 (쓰지 않음)
	$(MATCH_RUN) run --sample

match: ## 제재 매칭 본 실행 → aml.name_matches + data/match/model.json (ADR 0019)
	$(MATCH_RUN) run

match-learn: ## m 학습: Pairs 학습 표본 2만 쌍의 양성 쌍에서 수준별 빈도 → data/match/m.json (ADR 0020)
	$(MATCH_RUN) learn

match-learned: ## 제재 매칭 본 실행을 학습한 m으로 (make match-learn 뒤). 설계값으로 되돌리려면 make match
	$(MATCH_RUN) run --learned

match-eval: ## rapidfuzz vs Splink 비교표: 심은 300명 재현율, 정답지 밖 매치율, Pairs 표본 정밀도·재현율
	$(MATCH_RUN) eval

tiers-fit: ## 구간 경계 계산·미리 보기(보정 09-08~11, 쓰지 않음). 값은 detect/tiers.py BOUNDS에 적는다. make tiers-fit M=xgb_tabular
	uv run --extra ml --extra graph aml-detect tiers --fit --model $(or $(M),xgb_gnn)

tiers: ## BOUNDS로 aml.alerts.tier 채우기 + 확인 사건(09-10부터 시작) 놓침 0 검증 (ADR 0011·0027)
	uv run --extra ml --extra graph aml-detect tiers --model $(or $(M),xgb_gnn)

AGENT_RUN = uv run --extra agent --extra graph aml-agent

agent-check: ## 경보 하나에 도구 4개(경보·규칙 패턴·이웃·제재)를 불러 근거 꾸러미 표 (쓰지 않음). make agent-check A=계좌 D=2022-09-10
	$(AGENT_RUN) check --account $(A) --date $(D)

agent-cypher: ## 읽기 전용 Cypher 한 줄. make agent-cypher Q="MATCH (a:Account) RETURN a.id LIMIT 3"
	$(AGENT_RUN) cypher "$(Q)"

agent-draft: ## 순서도 전체: 꾸러미 → LLM 초안 → 인용 검사 → 저장 → 승인/반려 질문. llama-server 필요(make llm-serve). make agent-draft A=계좌 D=날짜
	$(AGENT_RUN) draft --account $(A) --date $(D) $(if $(X),--decision $(X))

agent-metrics: ## STR 3중 지표(ADR 0009): 초안 1회 → 인용 유효율·증거 지지율. 반사실까지: make agent-metrics A=계좌 D=날짜 C=-c
	$(AGENT_RUN) metrics --account $(A) --date $(D) $(C)

agent-eval-check: ## STR 3중 지표 20건 사전 점검: 🔴·🟡 경보 10건씩 고르기, Neo4j·llama-server 연결(쓰지 않음)
	$(AGENT_RUN) metrics-batch --check

agent-eval-sample: ## 경보 2건으로 끝까지(반사실 포함). 20건 예상 시간을 찍는다
	$(AGENT_RUN) metrics-batch --limit 2 -c

agent-eval: ## 🔴 10 + 🟡 10건에 3중 지표(반사실 포함). 결과는 data/agent/str_metrics/<띄운 모델>.jsonl. 끊기면 R=--resume, 같은 모델을 한 번 더는 T=r2
	$(AGENT_RUN) metrics-batch -c $(R) $(if $(T),--tag $(T))

agent-eval-compare: ## 모델마다 쌓인 agent-eval 결과를 한 표로(ADR 0033). 모델 바꾸기: make llm-serve LLM_MODEL=<저장소:양자화>
	$(AGENT_RUN) metrics-compare

agent-eval-rescore: ## 채점 코드를 고친 뒤 저장된 초안으로 유효율·지지율을 다시 세고 비교표 (모델 호출 없음, 몇 초)
	$(AGENT_RUN) metrics-rescore

graph-count: ## Neo4j 라벨별 노드 수·관계 수
	@docker exec aml-neo4j cypher-shell -u neo4j -p aml-local-only --format plain "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY label UNION ALL MATCH ()-[r]->() RETURN type(r) AS label, count(*) AS n ORDER BY label"

LLM_MODEL ?= bartowski/gemma-4-12B-it-GGUF:Q4_K_M

llm-serve: ## 로컬 LLM 서버(llama-server, Metal, Docker 밖) 띄우기. 포트 8090. 처음은 7.7GB 다운로드. 다른 모델: LLM_MODEL=<저장소:양자화>
	llama-server -hf $(LLM_MODEL) --jinja --port 8090 -c 16384

llm-probe: ## PoC P2: 도구 호출 5건·일반 질문 2건·인용 초안 2건을 보내 표로. 도구 호출 5/5·10초 이내가 통과
	uv run --extra agent aml-llm-probe

eval-split: ## 시간 분할(학습 < 09-08 ≤ 평가)·패턴별 사건 수·경보 예산 N 출력 (ADR 0007·0009). 쓰지 않음
	uv run aml-eval split

eval-hit: ## 패턴별 사건 적중률@경보 예산 (ADR 0009). 경보 parquet: make eval-hit A=--alerts=data/alerts.parquet
	uv run aml-eval hit-rate $(A)

eval-misses: ## 주 예산에서 못 잡은 사건 목록: 거래(달러)·특징 표 행·최고 점수/등수. 기본 xgb_gnn, 비교: make eval-misses A=--model=xgb_graph
	uv run aml-eval misses $(A)

eval-count: ## eval 테이블 점검. tx_labels와 joined는 aml.transactions 건수와 같아야 정상
	@echo "tx_labels   $$($(MAKE) -s trino-sql Q='select count(*) from eval.tx_labels')"
	@echo "laundering  $$($(MAKE) -s trino-sql Q='select count(*) from eval.tx_labels where is_laundering')"
	@echo "patterns    $$($(MAKE) -s trino-sql Q='select count(*) from eval.patterns')"
	@echo "joined      $$($(MAKE) -s trino-sql Q='select count(*) from eval.tx_labels l join aml.transactions t on l.tx_id = t.tx_id')"

lake-smoke: ## 창고 점검 (Lakekeeper에 테이블 만들고 SeaweedFS에 파일 생겼는지)
	uv run python scripts/lake_smoke.py

lake-ls: ## SeaweedFS warehouse 버킷의 파일 목록 (S3 API)
	@curl -s --aws-sigv4 "aws:amz:local-01:s3" --user aml-access:aml-secret-local-only \
	  "http://localhost:8333/warehouse?list-type=2" | grep -o '<Key>[^<]*' | sed 's/<Key>/  /'

trino: ## Trino SQL 셸 (query 프로필). 종료: quit
	docker exec -it aml-trino trino --catalog lakekeeper --schema aml

trino-sql: ## Trino에 SQL 한 줄. 예: make trino-sql Q="select count(*) from transactions"
	@docker exec aml-trino trino --catalog lakekeeper --schema aml --output-format TSV --execute "$(Q)"

partition: ## aml.transactions에 day(ts) 파티션 걸고 기존 파일 재작성. 끝나면 Flink 잡 취소·재제출 (infra/README.md)
	@docker exec -i aml-trino trino --catalog lakekeeper --schema aml --output-format TSV < infra/trino/partition_transactions.sql

partitions: ## aml.transactions 파티션별 건수·파일 수. HI-Small은 날짜 18개(09-01~18), 건수 합 = tx-count 가 정상
	@docker exec aml-trino trino --catalog lakekeeper --schema aml --output-format TSV --execute 'select partition, record_count, file_count from "transactions$$partitions" order by 1'

tx-count: ## 벨트(tx.raw) 건수와 창고(aml.transactions) 건수 비교. 같아야 정상
	@echo "kafka    $$(docker exec aml-kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server kafka:9092 --topic tx.raw | awk -F: '{s+=$$3} END{print s}')"
	@echo "iceberg  $$($(MAKE) -s trino-sql Q='select count(*) from transactions')"
