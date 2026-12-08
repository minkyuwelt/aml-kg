# 유사 프로젝트·최근 논문 조사와 차별화 평가
2026-12-08 · 조사 범위: GitHub 저장소는 README를 직접 읽어 확인, 논문은 arXiv 초록·2차 요약으로 확인(원문 PDF 미확인, 수치는 재확인 권장)

## 1. 유사 공개 프로젝트

| 프로젝트 | 하는 것 | 하지 않는 것 |
|---|---|---|
| brsah/aml-triage-agent | 룰+XGBoost 경보 → LangGraph 12노드 → FinCEN RAG 인용 → 결정론 검증기 → 4-eyes 승인. Ollama qwen2.5:3b | 그래프 DB, 스트리밍 없음 |
| fahad2932/aml-case-agent | 보고서를 주장 목록으로 보고 주장마다 레코드 id 인용 → 검증기 → 3회 실패 시 삭제. CI에서 진성 사건 종결 시 실패 | 그래프, ML 없음. 40건 합성 |
| 999Aadil-NULL/sentinel-aml | **IBM HI-Small**. 스코어카드 + 유형 RAG + LangGraph interrupt + 인용 검증. 시간 분리(9/1~6, 9/7~10). PR-AUC 0.19 | 거래 단위 ML/GNN, 그래프 DB 없음 |
| likitha-reddy-ux/Graph-Based-AML | Elliptic BTC. GraphSAGE vs XGBoost → Neo4j → LangGraph SAR 초안 → 승인 | 공식 인용 체계 없음. XGBoost가 GNN을 이김 |
| dhirajpatra/AML-Guard | Redpanda → 스트림 처리 → Neo4j+GDS + **AML 온톨로지(언급만)** | 에이전트·SAR·UI 미완. SHACL 없음 |
| tridaai/blueprint-aml-investigations | LangGraph, 해시체인 케이스 파일, SeaweedFS 증거 저장, 인용 없는 숫자 거부 | 그래프·ML 없음 |
| Yashap-96/FIU_CoAgent | Co-Investigator AI 논문 구현. 14 에이전트, FinCEN 5W1H SAR, IBM 데이터 | 문장 단위 인용 없음. 클라우드 LLM |
| IBM/Multi-GNN | GIN/GAT/PNA + ego ID·port numbering, HI-Small 전처리 | 모델 연구 코드만 |
| neo4j-product-examples/graphrag-kyc-agent | Neo4j MCP + text2cypher(Gemma3-4B) KYC 그래프 | 점수·SAR·승인·평가 없음 |

Splink + OpenSanctions 공개 데모, Kafka→Flink→Iceberg→Trino를 AML에 묶은 단일 저장소는 **찾지 못함**.

## 2. 최근 논문

| 논문 | 기여 | 우리 활용 |
|---|---|---|
| Explainable AML Triage with LLMs (arXiv 2604.19755, 2026) | 증거 꾸러미 + 인용 강제 출력 계약 + **반사실 검사**. 인용 유효성 .98, 증거 지지 .88, 반사실 충실도 .76 | STR 평가 지표 셋을 그대로 채택 |
| Ontological Knowledge Blocks (arXiv 2605.23297, 2026) | 규제 → OWL + SHACL + PROV-O, 프로파일별 검증 | 근거 id에 PROV-O 출처(스냅샷·시각) 부착 |
| Co-Investigator AI (arXiv 2509.08380, 2025) | 역할 분리 에이전트 SAR 작성, Agent-as-Judge | 역할 분리 참고 |
| OpenSanctions Pairs (arXiv 2603.11051, 2026) | 755K 쌍 벤치마크, LLM이 전문가 판정 재현 | Splink → 경계만 LLM 설계의 근거 |
| Can Open LLMs Clear Sanctions-Screening Alerts? (arXiv 2611.28914) + Fed FEDS 2025-092 | 결정론 검사 뒤에서만 LLM, fuzzy→LLM 캐스케이드 | 캐스케이드 비교표 형식 |
| AMLworld-Compact (arXiv 2610.13627, 2026) | HI-Small 평가 축소. 오픈 LLM은 탐지에서 예측 수준 | 9B는 설명·작성만 맡긴다는 근거 |
| GARG-AML (arXiv 2506.04292, 2025) | 2-hop 이웃 기반 해석 가능 점수, **패턴별 AUC** | 패턴 단위 평가 표 형식, XGBoost 특징 |
| Multi-GNN(AAAI 2024), SALT-GNN(2607.10131), Tide(2603.01863) | ego ID·port numbering, 시간 분할 60/20/20 표준 | GraphSAGE에 reverse MP·port numbering |

## 3. 평가

**이미 흔한 것**: LangGraph 조사 에이전트 + 사람 승인 + SAR 초안(7개 이상), 인용·숫자 코드 검증기(3곳이 이미 함), HI-Small XGBoost/GNN, Neo4j+GDS 데모, 로컬 LLM.

**드문 것(우리가 가진 것)**: (a) 스트리밍 레이크하우스 전체를 AML에 연결, (b) **SHACL 실행** 적재 관문, (c) Splink + OpenSanctions + 경계만 LLM, (d) 사건(패턴) 단위 적중률 평가, (e) 반사실 검사.

## 4. 4주 안에 가능한 차별화 추가 (우선순위)

| # | 추가 | 근거 | 비용 |
|---|---|---|---|
| 1 | **STR 3중 지표** 자동 산출: 인용 유효성 / 증거 지지 / 반사실 충실도(근거 하나 제거 → 재생성 → 해당 문장 소멸?) | 2604.19755. 공개 재현 코드 없음 | 3주차 에이전트 PR에 평가 모듈 +1일 |
| 2 | **패턴별 리더보드**: 8유형별 사건 적중률@경보 예산 + 분할 날짜 명시 | GARG-AML만 논문에서 함 | 2주차 평가 코드에 표 하나 |
| 3 | **SHACL 관문 지표 + PROV-O**: 위반 유형별 거부 수·지연(ms)을 테이블로, 근거 id에 Iceberg 스냅샷·처리 시각 | 2605.23297 | 2주차 적재기 +0.5일, 3주차 +0.5일 |
| 4 | **매칭 캐스케이드 ablation**: Splink만 / Splink+경계 LLM / LLM만 3구성 | Fed 논문 형식 | 이미 계획(4열 비교표)에 가까움 |
| 5 | **재현성**: `make eval` 한 번으로 모든 표 재생성, 9B↔4B 교체 시 지표 변화 1줄 | — | 4주차 |

## 출처
- https://github.com/brsah/aml-triage-agent · https://github.com/fahad2932/aml-case-agent · https://github.com/999Aadil-NULL/sentinel-aml
- https://github.com/likitha-reddy-ux/Graph-Based-AML-Investigation-Workflow · https://github.com/dhirajpatra/AML-Guard-a-Real-Time-Money-Laundering-Detection
- https://github.com/tridaai/blueprint-aml-investigations · https://github.com/Yashap-96/FIU_CoAgent · https://github.com/IBM/Multi-GNN
- https://github.com/neo4j-product-examples/graphrag-kyc-agent · https://github.com/chansmi/OSINT_entity_resolution · https://github.com/B-Deprez/GARG-AML
- https://arxiv.org/abs/2604.19755 · https://arxiv.org/abs/2605.23297 · https://arxiv.org/abs/2509.08380 · https://arxiv.org/abs/2603.11051
- https://arxiv.org/abs/2611.28914 · https://arxiv.org/abs/2610.13627 · https://arxiv.org/abs/2506.04292 · https://arxiv.org/abs/2607.10131 · https://arxiv.org/abs/2603.01863
- https://www.federalreserve.gov/econres/feds/can-llms-improve-sanctions-screening-in-the-financial-system-evidence-from-a-fuzzy-matching-assessment.htm
