# AML 경보 분류·조사 보조 에이전트 — 기술 스택 선정 (v2, 최신 논문 반영)

작성일 2026-12-07 · 개인 프로젝트(1인) · 문제 정의는 `docs/problem-definition.md` (확정)
v1(초안)과 달라진 결정은 ✱ 표시. 바뀐 이유는 모두 2026년 논문·릴리스 조사에서 나왔고 출처를 끝에 적었다.

> 경보를 점수와 근거로 🟢 자동 종결 / 🟡 조사관 검토 / 🔴 우선 검토로 나누고, 조사관이 경보를 열면 에이전트가 근거를 모아 STR 초안까지 쓴다. 자동 종결은 평가 세트에서 놓친 세탁 0건인 구간에서만 켠다. 신고 결정은 사람이 한다.

## 0. 가정

| 항목 | 가정 | 근거 |
|---|---|---|
| 기간 | **4주** (2026-12-08 ~ 2027-01-04), 첫 2일은 PoC | 새 기술이 8개 이상 |
| 인원 | 1인, Claude Code와 짝 작업 | 사용자 |
| 장비 | ✱ MacBook Pro M6, 통합 메모리 32GB (ADR 0003). 쓰는 Docker 이미지 전부 arm64 제공 확인(Kafka 4.3, Flink 2.1, Lakekeeper, SeaweedFS, Trino, Neo4j, Postgres 17) | 사용자 확인, `docker manifest inspect` 12/7 |
| 비용 | 0에 가깝게. 외부 LLM은 합성 데이터 채점 보조에만 | 사용자 |
| 목적 | 학습 + 포트폴리오. 실제 운영 없음 | 사용자 |
| 학습 조건 | 기존 기술(Airflow, PostgreSQL, DuckDB, Dagster, ChromaDB, Ollama, FastAPI, React, Streamlit)은 **핵심 학습 대상에서 뺀다**. 부수 자리에서 재사용은 허용 | 사용자 |
| 비교군 운영 | 탈락 기술도 **가능하면 프로젝트 안에서 실제로 돌려 숫자로 비교**한다. 못 돌리는 것은 문서상 비교군으로 남긴다 | 사용자 요청 |

## 1. 요구사항

### 데이터 특성 (선택을 가장 크게 가르는 것)
- **원천**: IBM AML 합성 거래(Kaggle, CDLA-Sharing-1.0). HI-Small 약 500만 건, 세탁 라벨 약 0.10%, 패턴 파일(순환·집금·분산 등) 포함.
- **모양**: 계좌 → 계좌 송금의 **방향 있는 다중 그래프**. 같은 두 계좌 사이에 거래가 여러 번.
- **흐름**: 원래는 CSV 배치. 타임스탬프 순으로 **재생해 실시간 흐름처럼** 만든다.
- **빈 곳**: 고객 이름·국적·법인 정보가 없다 → KYC를 합성으로 붙인다. 제재 매칭 정답지는 ✱ **OpenSanctions Pairs**(2026, NeurIPS 데이터셋 트랙; 실제 제재 명단 쌍에 사람이 매긴 정답)를 1차로 쓰고, 내가 심은 철자 변형은 2차로 쓴다. 심은 변형만 쓰면 실제보다 쉽게 나온다는 v1의 약점을 줄인다.
- ✱ **일반화 점검용 2차 데이터**: Tide(2026, 시간 역학을 넣은 AML 생성기, LI 0.10%). 여유가 있으면 IBM 데이터로 학습한 모델이 Tide에서도 버티는지 본다.

| ID | 요구사항 | 기술 선택에 주는 영향 |
|---|---|---|
| F1 | 거래를 시간순 이벤트로 받아 소비자 3곳(원본 보관·특징 계산·그래프 적재)에 나눠 준다. 처음부터 다시 재생할 수 있어야 한다 | 오프셋을 기억하는 로그 브로커 |
| F2 | 계좌별 시간 창(1h/24h) 집계: 입출금 횟수·금액, 상대 계좌 수, 기준 금액 바로 아래 쪼개기 송금. 늦게 온 거래도 처리 | 이벤트 시간·워터마크·상태를 지원하는 스트림 처리기 |
| F3 | 원본과 특징을 보관하고, 쓰는 동안에도 SQL로 조회. 학습셋 생성, "경보 당시 데이터" 재현 | 동시 쓰기·읽기, 스냅샷 |
| F4 | 계좌·고객·법인·거래·제재대상을 온톨로지 기반 그래프로 **증분** 반영. 새 계좌가 계속 들어온다 | 그래프 DB, 제약 검증, **귀납적**(안 본 노드도 점수 매기는) 모델 |
| F5 | 그래프 패턴 탐지(순환, 다단계 경유) + 그래프 알고리즘 특징(커뮤니티, 중심성) | 경로 질의 + 알고리즘 라이브러리 |
| F6 | 경보 점수 모델(라벨 0.1%) → 세 구간. 🟢는 평가 세트에서 놓친 세탁 0건일 때만. 일부는 재검토 큐 | 기준선 + 도전 모델, 실험 기록, 경계 결정 기록 |
| F7 | 고객 이름 ↔ 제재 명단 매칭(철자·순서·음역·별칭). 매칭에 이유를 붙인다 | 설명 가능한 엔티티 매칭 |
| F8 | 조사 에이전트: 경보 → 주변 그래프 → 제재 확인 → 근거 경로 → STR 초안 → **사람 승인**. 추가 질문 | 상태·중단점 있는 에이전트 흐름, 그래프 질의 |
| ~~F9~~ | ~~에이전트 도구를 외부 AI 클라이언트에서도 쓰기~~ (ADR 0017로 철회) | — |
| F10 | ✱ 조사관 콘솔: 경보 큐(정렬·필터·구간 색), 근거 경로 그래프(클릭해 확장), STR 초안 읽고 고치고 승인. 실무 도구에 가까운 완성도 | 전문 UI 프레임워크 + 그래프 시각화 라이브러리 + 에이전트 중단점을 화면에 연결하는 규약 |
| N1 | **근거**: 모든 경보·보고서 문장에 거래 ID·경로·점수가 붙는다. 근거 없는 주장 0 | 경로 반환 질의, **출력 계약**(인용 필수 형식), 자동 검사 |
| N2 | 지연: 재생 거래 유입 → 경보 수십 초 이내 | 스트림 처리 |
| N3 | **측정**: 자동 종결 구간 놓친 세탁(=0), 자동 종결 비율, 상위 100건 재현율, PR-AUC, 매칭 정밀도·재현율, STR 근거 없는 문장 0, ✱ **인용 유효율·증거 지지율·반사실 충실도**(2604.19755 3중 지표), ✱ **패턴별 사건 적중률@경보 예산**(ADR 0009), 추가 질문 정답률 | 실험 추적, 고정 평가 세트, `make eval` |
| N4 | 재현성: 멱등 적재. 그래프는 원본에서 다시 만들 수 있는 파생물 | 원본 저장소 분리 |
| N5 | 고객 데이터는 외부 LLM에 보내지 않는다(망분리 가정) | 로컬 LLM 서빙 |
| C1 | 1인, 4주 | 도구 수 최소화, 컷 라인 |
| C2 | **노트북 한 대.** ✱ 맥 M6 32GB 통합 메모리. Docker는 GPU를 못 쓴다 | 프로필 분리, llama-server는 Docker 밖(Metal), Docker 16GB 안팎 |
| C3 | 학습 목표: 공고 요구 기술 중 안 써 본 것 | 기존 도구로 끝나는 자리에도 새 기술 선택 가능. 단 이유를 숨기지 않음 |
| C4 | 비용 ≈ 0 | 오픈소스, 로컬 |
| C5 | 라이선스: IBM CDLA-Sharing-1.0, OpenSanctions CC BY-NC 4.0, OpenSanctions Pairs **CC BY-NC 4.0(확인 완료, 12/7)** | 모두 비상업 학습·포트폴리오에는 문제없음. 상업 전환 시 OpenSanctions 라이선스 필요 |

## 2. 최종 스택 한눈에 보기

| 영역 | 선정 | 새 기술? | 한 줄 이유 | 프로젝트 안 비교군 |
|---|---|---|---|---|
| 이벤트 브로커 | **Apache Kafka 4.3** (KRaft 단일 노드) | 🆕 | 소비자 3곳 분배 + 오프셋 재생 (F1) | — (Redpanda는 문서 비교군) |
| 스트림 처리 | **Apache Flink 2.1 (Scala 2.12, Java 17) + `iceberg-flink-runtime-2.1` 1.11.x**, Flink SQL 위주 | 🆕 | 이벤트 시간 창·늦은 거래·체크포인트 복구 (F2, N2) | ✱ RisingWave: 메모리 부족 시 교체 후보, 같은 SQL로 지연 비교 |
| 레이크 테이블 | **Apache Iceberg + Lakekeeper** | 🆕 | 쓰는 동안 읽기, 시간 여행 (F3, N1) | DuckLake 1.0은 Flink 미지원 → 문서 비교군 |
| 객체 저장소 | **SeaweedFS** (2안 Garage) | 🆕 | MinIO 유지보수 모드 (C4) | — |
| SQL 엔진 | **Trino** | 🆕 | 학습셋·조사 SQL (F3) | — |
| 온톨로지 | **FIBO 일부 + OWL(Turtle) + SHACL** (rdflib·pySHACL) | 🆕 | 적재 전 제약 관문 (F4, N1) | — |
| 그래프 DB·분석 | **Neo4j + GDS**(커뮤니티판, 알고리즘 전부 포함·4코어 제한) | 부분 🆕 | 경로 질의 + 커뮤니티·중심성 (F5) | FalkorDB·Memgraph는 문서 비교군 |
| 탐지 모델 | **XGBoost 기준선 → PyG GNN 도전** ✱ 참고 모델을 2026 논문으로 갱신: 귀납적 GraphSAGE+, 설명 가능한 GATv2 | 🆕 | 다중 그래프 간선 분류, 새 계좌도 점수 (F4, F6) | ✱ GARG-AML식 해석 가능한 집금·분산 특징 세트를 **셋째 비교군**으로 |
| 엔티티 매칭 | ✱ **2단계 캐스케이드: Splink → 경계 구간만 로컬 LLM 판정** | 🆕 | 확률 매칭은 빠르고 설명 가능, LLM은 어려운 쌍만 (F7, N1) | rapidfuzz 단독 / Splink 단독 / LLM 단독 — 정확도와 처리 시간 같이 비교. 3주차: Splink + rapidfuzz 비교군 구현(ADR 0019), LLM 단계는 경계 구간 수 실측 뒤 |
| 에이전트 | **LangGraph** ✱ + 근거 꾸러미·인용 출력 계약·반사실 점검 (2604.19755 구조) | 🆕 | 분기·반복·사람 승인 interrupt (F8, N1) | Pydantic AI(도구 승인 기능)는 문서 비교군 |
| 자연어 → Cypher | **고정 템플릿 기본 + 검증 장치 붙은 Text2Cypher 실험** | 🆕 | 10B 미만 모델 정확도가 낮다는 벤치마크 → 템플릿이 기본 (F8, N1) | 템플릿 vs Text2Cypher, 질문 40개 |
| ~~도구 공개~~ | ~~MCP Python SDK~~ → 내부 함수만 (ADR 0017) | — | 소비 클라이언트가 LangGraph 하나뿐, 외부 클라이언트는 안전 규칙과 충돌 | — |
| LLM 서빙 | ✱ **llama.cpp `llama-server` + Qwen3.5-9B GGUF Q4_K_M** (OpenAI 호환 API, Metal, Docker 밖) | 🆕 | 맥에서 도구 호출이 실제로 되고 가장 단순한 쪽 (C2, N5) | ✱ **vllm-metal**(vLLM 공식 Apple Silicon 플러그인, 2026-09): 4주차 여유 시 같은 요청 20건으로 지연·동시성 비교 (C3) |
| 실험·추적 | **MLflow 3** (`mlflow.langgraph.autolog()`) | 🆕 | 모델 실험 + 에이전트 trace 한곳, Apache-2.0 (N3) | Langfuse(MIT)·Phoenix(ELv2)는 문서 비교군 |
| 화면 | ✱ **Next.js(TypeScript) + shadcn/ui + TanStack Table + Neo4j NVL(그래프) + CopilotKit/AG-UI(에이전트·승인 패널)** | 🆕 (React만 경험) | 조사관 콘솔: 경보 큐 표, 근거 경로 그래프, STR 초안 승인이 한 화면 (F10, F8, N1) | Streamlit은 1주차 내부 점검용으로만. 컷 라인 시 AG-UI → REST 승인 버튼 |
| 실행 환경 | Docker Compose 프로필 + Makefile | 재사용 | 필요한 서비스만 켬 (C2) | — |

```
IBM AML CSV ─(재생기)→ Kafka 4.3 [tx.raw]
                          │
     ┌────────────────────┼─────────────────────────┐
     ▼                    ▼                         ▼
Flink SQL: 원본 보관   Flink SQL: 시간 창 특징    그래프 적재기(Python)
     │                 → Kafka [acct.features]    pySHACL 검증 → Neo4j MERGE
     ▼                    │                         ▼
Iceberg (Lakekeeper + SeaweedFS) ◀┘              Neo4j + GDS
     │  ▲ 학습셋                                (계좌·고객·법인·제재대상)
     ▼  │
   Trino ──→ XGBoost / GARG식 특징 / PyG GNN ──(MLflow)──→ 점수 → 세 구간
                                                                │
OpenSanctions ─→ Splink ─(경계 쌍만)→ 로컬 LLM 판정 ─→ :MATCHES ─┤
                                                                ▼
                    LangGraph 조사 에이전트 (llama-server, Qwen3.5-9B)
                    ├─ 근거 꾸러미 수집 (템플릿 Cypher / 검증된 Text2Cypher / Trino)
                    ├─ 인용 필수 출력 계약 → 자동 검사 (인용 유효·근거 지지)
                    ├─ 반사실 점검 (근거 하나 빼면 결론이 바뀌나)
                    └─ STR 초안 → interrupt → 사람 승인
                                │
                  Next.js 조사관 콘솔 (경보 큐 | NVL 근거 그래프 | AG-UI 승인 패널)
```

### 설계 원칙 한 줄 (2026 자료에서 공통으로 나온 것)
**"모델은 읽고, 코드가 결정하고, 사람이 승인한다."** 🟢 자동 종결 여부는 LLM이 아니라 **점수 경계 코드**가 정한다. LLM은 근거를 모아 문장으로 쓰는 일만 한다. 같은 원칙이 공개 구현(sbolla-ai/aml-alert-agent)과 InfoQ SAR 초안 아키텍처 글에 나온다.

### 노트북 메모리 예산 (P3 실측 `docs/runs/2026-12-08-memory-mac.md`)

| 프로필 | 서비스 | RAM (한도 합 / 유휴 사용) |
|---|---|---|
| `stream` | Kafka, Flink JM+TM, Lakekeeper(+Postgres), SeaweedFS | 5.5GiB / 3.3GiB |
| `query` | Trino | 4GiB / 3.2GiB (JVM이 힙을 미리 잡음) |
| `graph` | Neo4j (heap 2G + page cache 2G) | 4~5GB (추정, 그래프 PR에서 실측) |
| (Docker 밖) | llama-server, Metal (모델 6.2GB + KV 캐시) | 7GB 안팎, 호스트 메모리 |

GNN 학습과 `stream` 전체를 동시에 띄우지 않는다.

## 3. 결정별 비교

기호: ◎ 매우 적합 · ○ 적합 · △ 약함 · ✕ 부적합

### 결정 1: 스트림 처리 (중요도: 높음)

처음 쓰는 이름 한 줄: **Flink**는 들어오는 이벤트를 시간 창으로 묶어 계산하는 분산 처리기. **RisingWave**는 같은 일을 PostgreSQL 문법으로 하는 "스트리밍 데이터베이스"(Rust, JVM 없음).

| 기준 | **Flink SQL** | RisingWave | Spark Structured Streaming | Python 소비자(Quix 등) |
|---|---|---|---|---|
| F2 이벤트 시간 창·워터마크 | ◎ | ◎ | ○ 마이크로배치 | ○ 직접 설계 |
| N2 지연 | ◎ 레코드 단위 | ◎ | ○ 초 단위 | ◎ |
| F3 Iceberg 쓰기 | ◎ 공식 커넥터 | ○ Iceberg 싱크 있음(확인 필요) | ◎ | △ PyIceberg 별도 |
| C2 노트북 | △ JVM 2개 | ◎ 단일 바이너리 | △ | ◎ |
| C3 공고 | ◎ 카카오뱅크 명시 | △ | ◎ 토스증권·업비트 | ✕ |
| 단점 | 커넥터 jar 버전 맞추기 | 자료가 대부분 벤더 글, 공고에 없음 | 무겁고 지연 큼 | 상태 복구·정확히 한 번 직접 |

- **선정**: Flink SQL.
- **RisingWave가 나았을 조건**: PoC P3에서 `stream` 프로필이 10GB를 넘으면. SQL이 거의 같아 옮기기 쉽다. → **1차 백업 겸 비교군**.
- **Spark**: 배치 학습셋이 중심이면. **Python 소비자**: 학습 목표가 없으면. 정직하게, 500만 건은 Python으로도 된다.

### 결정 2: 이벤트 브로커 (중요도: 중간)

| 기준 | **Kafka 4.3** | Redpanda | 브로커 없음 |
|---|---|---|---|
| F1 분배·재생 | ◎ | ◎ | ✕ |
| C2 | ○ KRaft 전용(ZooKeeper 제거), 단일 노드 | ◎ | ◎ |
| C3 | ◎ | △ | ✕ |
| 부가 | ✱ 4.2부터 **Queues(KIP-932, share group)** 정식 → 🟡 경보 큐를 "조사관 여러 명이 건별로 확인(ack)" 방식으로 소비하는 데 쓸 수 있음(선택 과제) | — | — |

- **선정**: Kafka 4.3 KRaft 단일 노드. **Redpanda가 나았을 조건**: RAM 16GB 이하.

### 결정 3: 레이크 저장 (중요도: 중간~높음)

처음 쓰는 이름 한 줄: **Iceberg**는 Parquet 파일 묶음에 "테이블"과 "버전"을 붙여 주는 규격. **Lakekeeper**는 그 테이블 목록을 관리하는 카탈로그 서버(Rust). **DuckLake**는 메타데이터를 그냥 SQL DB에 넣자는 2026년 신규 규격.

| 기준 | **Iceberg + Lakekeeper + Trino** | DuckLake 1.0 (2026-04) | Parquet + DuckDB (기존) | PostgreSQL (기존) |
|---|---|---|---|---|
| F3 쓰는 동안 읽기 | ◎ 스냅샷 격리 | ◎ | ✕ 단일 쓰기 잠금 (dart-kg 경험) | ○ |
| F3 시간 여행 | ◎ | ◎ | ✕ | △ 직접 설계 |
| Flink 쓰기 | ◎ | ✕ 미확인 | — | ○ JDBC |
| C2 | △ 서비스 3개 | ◎ | ◎ | ○ |
| C3 | ◎ 토스증권·넥스트증권·업비트 | △ 신생 | ✕ | ✕ |

- **선정**: Iceberg + Lakekeeper + SeaweedFS + Trino.
- **DuckLake가 나았을 조건**: 스트림 쓰기가 Flink가 아니라 DuckDB/Python이면. Thoughtworks도 "초기 단계"로 분류.
- 객체 저장소: SeaweedFS 1안, Garage 2안, MinIO 제외(2025-10 유지보수 모드).

### 결정 4: 그래프 DB·분석 (중요도: 높음)

| 기준 | **Neo4j + GDS** | Memgraph + MAGE | FalkorDB | NetworkX + PyG만 |
|---|---|---|---|---|
| F5 가변 길이 경로·순환 | ◎ | ◎ | ◎ 질의 지연 최저(2026-04 벤치) | △ |
| F5 알고리즘 | ◎ 커뮤니티판에 **알고리즘 전부**, CPU 4코어 제한 | ○ 표준 알고리즘은 커뮤니티, 동적 알고리즘은 유료 | △ 목록 불명확 | ○ |
| F4 증분 반영 | ○ 배치 MERGE | ◎ Kafka 스트림 내장 | ○ | ✕ |
| C3 | ◎ KB "Neo4j GDS 이상탐지" 우대 | △ | ✕ | ✕ |

- **선정**: Neo4j + GDS. dart-kg와 DB는 같지만 쓰는 쪽(GDS·증분 적재·GNN 입력)이 다르다.
- **Memgraph가 나았을 조건**: 그래프 안에서 실시간 트리거로 경보를 내야 하면. **FalkorDB**: 질의 지연이 병목이면.

### 결정 5: 탐지 모델 (중요도: 높음) ✱ 참고 논문 갱신

| 기준 | XGBoost + 표·GDS 특징 (기준선) | ✱ GARG-AML식 해석 가능 특징 (비교군 2) | **PyG GNN** (도전) | GDS ML 파이프라인 |
|---|---|---|---|---|
| F6 간선 분류·다중 그래프 | △ 이웃을 특징으로 요약 | ○ 집금·분산 전용 설계 | ◎ Multi-GNN 계열 | △ |
| F4 새 계좌(귀납) | ◎ | ◎ | ○ GraphSAGE+ 같은 귀납형이면 ◎, 전이형이면 ✕ | △ |
| N1 설명 | ◎ SHAP | ◎ 특징 자체가 해석 가능 | △ GATv2 주의 가중치로 부분 설명 | ○ |
| C1 기간 | ◎ 1일 | ◎ 1일 | △ 3~4일 | ○ |
| 2026 공개 수치(HI-Small) | XGBoost AUPRC 38.46% (같은 논문의 기준선) | — | GATv2(양방향 간선 갱신) AUPRC 64.85%, F1 68.42% (2609.37155, 초록·표 확인 완료. 시간 분할 사용) | — |

- **선정**: 셋을 **같은 시간 분할 평가**에 올리고, 결과를 보기 전에 채택 규칙을 고정한다. "GNN은 기준선을 넘을 때만 기본값." 비교군 2는 하루면 만들 수 있고 설명이 좋아 🟢 근거 한 줄을 만들기 쉽다.
- ✱ GNN은 **귀납형**(GraphSAGE 계열)을 우선한다. 이유: F4대로 새 계좌가 계속 들어오는데, 전이형은 새 노드마다 재학습이 필요하다.
- ✱ 여유가 있으면 TCEE(ICAIF '26) 아이디어처럼 계좌별 거래 시계열 요약을 간선 특징으로 넣어 본다. 선택 과제.
- **GDS ML이 나았을 조건**: 모든 것을 Neo4j 안에서 끝내야 할 때.

### 결정 6: 엔티티(제재 이름) 매칭 (중요도: 중간~높음) ✱ 선정 변경

처음 쓰는 이름 한 줄: **Splink**는 "이름 비슷함, 생년 같음" 같은 항목마다 확률 가중치를 매겨 두 기록이 같은 사람일 확률을 내는 라이브러리(Fellegi-Sunter 모델). 가중치가 그대로 "왜 같은 사람인가"의 설명이 된다.

2026년 근거:
- OpenSanctions Pairs(NeurIPS 2026): 규칙 기반 매처 F1 91.3% vs GPT-4o 98.9% vs 로컬 14B 모델 98.2%. 규칙은 과매칭, LLM은 음역(다른 문자 체계)에서 약함 → **서로 다른 데서 틀린다**.
- 연준 연구(2025-09): LLM이 오탐 92% 감소, 탐지 11% 증가. 단 **4자릿수 배 느림**. 어려운 쌍만 LLM에 보내는 **캐스케이드**가 정확도는 같고 약 2배 빠름.

| 기준 | rapidfuzz 규칙 | Splink 단독 | 로컬 LLM 단독 | **Splink → LLM 캐스케이드** |
|---|---|---|---|---|
| F7 철자·순서·별칭 | ○ | ◎ | ◎ | ◎ |
| F7 음역 | △ | △ | △ (논문에서도 약점) | △ → 한계로 기록 |
| N1 이유 설명 | ○ | ◎ 항목별 가중치 | ○ 문장 설명(검증 필요) | ◎ 가중치 + 경계 쌍만 문장 |
| 처리 시간(합성 KYC 수만 건 × 명단) | ◎ | ◎ | ✕ 8GB 로컬에서 수 시간 | ○ |
| 학습 가치 | ✕ | ◎ | ○ | ◎ 둘 다 |

- **선정**: 캐스케이드. Splink로 전부 점수 → 확실한 구간은 그대로 → **경계 구간**(예: 확률 0.3~0.8)만 로컬 LLM에게 "같은 사람인가, 이유는"을 묻고, 답은 **구조화 출력**(JSON)으로 받아 코드가 검사.
- **비교군 운영**: 네 열 전부 같은 정답지(OpenSanctions Pairs 표본 + 심은 변형)로 정밀도·재현율·처리 시간을 잰다. 이 표 하나가 포트폴리오 핵심 숫자 중 하나다.
- **yente(OpenSanctions 공식 매칭 API)가 나았을 조건**: 상시 서비스가 목표면. Elasticsearch가 따라온다.

### 결정 7: 에이전트 프레임워크 (중요도: 높음)

| 기준 | **LangGraph 1.x** | Pydantic AI | Google ADK 2.x | SDK 직접 루프 |
|---|---|---|---|---|
| F8 사람 승인(STR 확정 전 멈춤) | ◎ interrupt + 체크포인트, 재시작 후 이어감 | ○ 도구 호출 승인 플래그 | ○ Task API로 추가됨 | △ |
| F8 분기·반복 | ◎ 상태 그래프 | ○ | ○ | ○ |
| 수업 연결 | ◎ 16·17강 | — | — | — |
| N3 추적 | ◎ MLflow autolog | ○ | ○ | △ |

- **선정**: LangGraph. 2026 비교 글들이 사람 개입(HITL) 항목에서 가장 꾸준히 꼽는 쪽이고, 수업과도 맞는다.
- **Pydantic AI가 나았을 조건**: 흐름이 단순하고 타입 안전성이 더 중요하면.
- ✱ **에이전트 내부 구조**는 2604.19755(Penn State, 2026-03)를 따른다. 논문 수치는 PR-AUC 0.75, 인용 유효율 0.98, 근거 지지율 0.88, 반사실 충실도 0.76.
  1. **근거 꾸러미**: 경로·거래·매칭 결과를 먼저 모아 ID를 붙인다.
  2. **출력 계약**: 모든 문장에 근거 ID 인용, "지지 근거"와 "반대 근거"를 나눠 쓰게 강제한다.
  3. **자동 검사**: 인용된 ID가 꾸러미에 실제로 있는지(인용 유효율), 문장이 근거와 맞는지(근거 지지율, 20건은 사람 채점).
  4. **반사실 점검**: 근거 하나를 빼고 다시 물었을 때 결론과 이유가 일관되게 바뀌는지.
  이 네 개가 N1 "근거 없는 주장 0"을 숫자로 만드는 장치다.

### 결정 8: 자연어 → 그래프 질의 (중요도: 중간)

| 기준 | **고정 템플릿 (기본)** | Text2Cypher (검증 장치 5개) | 미세조정 Text2Cypher |
|---|---|---|---|
| N1 정확·안전 | ◎ | △ CypherBench: 10B 미만 모델 실행 정확도 20% 미만 | ○ 미세조정이 효과 큼(Text2GQL 8B 45%) |
| 유연성(추가 질문) | △ 질문 유형 고정 | ◎ | ◎ |
| C1 | ◎ | ○ | ✕ 학습 데이터·시간 |

- **선정**: 템플릿 기본 + Text2Cypher는 **실험**. 검증 장치 5개(읽기 전용·EXPLAIN·허용 라벨·행 수 상한·템플릿 되돌림)는 그대로. 기대치는 낮게 잡고, "작은 모델에서 어디까지 안전하게 쓸 수 있나"를 결론으로 삼는다.
- ✱ 질문 40개는 PIPE-Cypher(2026-06) 방식처럼 **우리 그래프 스키마에서 자동 생성 + 손 검수**로 만든다.

### 결정 9: LLM 서빙 (중요도: 중간) ✱ 선정 변경

처음 쓰는 이름 한 줄: **llama.cpp**는 양자화된 모델(GGUF 파일)을 작은 GPU·CPU에서 돌리는 C++ 엔진이고, `llama-server`는 그것을 OpenAI 호환 API로 띄우는 서버. **vLLM**은 큰 GPU에서 여러 요청을 동시에 빨리 처리하도록 만든 서빙 엔진.

| 기준 | **llama-server (llama.cpp)** | vLLM | SGLang | Ollama (기존) |
|---|---|---|---|---|
| C2 8GB에서 도구 호출 | ◎ 2026 글들이 8GB에서는 llama.cpp 계열을 권함, `--jinja`로 모델 템플릿 적용 | △ "8GB에서 비실용적" 평가, 14B Q4가 12GB→16GB 필요 | △ 근거 전부 H100급 | ◎ (내부가 llama.cpp) |
| N5 로컬 | ◎ | ◎ | ◎ | ◎ |
| 동시 처리 | ○ | ◎ | ◎ | △ |
| C3 공고(PwC 폐쇄망 서빙) | ○ | ◎ | ○ | ✕ 이미 씀 |
| 에이전트 코드 영향 | 없음(OpenAI 호환) | 없음 | 없음 | 없음 |

- **2026-12-31 바뀜**: 초안 모델은 Gemma 4 12B Q4_K_M(7.66GB)로 바꿨다. 이유와 되돌리는 조건은 ADR 0033. 아래는 12-07의 선정.
- **선정**: llama-server + **Qwen3.5-9B Q4_K_M(약 6.6GB)**. 안 되면 Qwen3-8B Q4 → Qwen3.5-4B.
- v1에서 vLLM을 고른 이유는 학습 가치(C3)였다. 그런데 8GB에서 뜨지 않는 엔진은 4주 안에 배울 수 없다. **vLLM은 4주차 선택 과제**로 내린다. 뜨면 같은 요청 20건으로 지연·동시성을 llama-server와 비교해 표로 남긴다. 그러면 "둘 다 써 봤고 8GB에서는 이래서 이쪽"이라고 답할 수 있다.
- **Ollama로 돌아갈 조건**: llama-server 도구 호출 형식이 불안정하면. 코드는 안 바뀐다.

### 결정 10~13: 가벼운 결정

| 결정 | 선정 | 비교군·조건 |
|---|---|---|
| ~~도구 공개 (중)~~ | ~~MCP Python SDK 2.x~~ → 도구 5개는 `agent/tools.py` 내부 함수로만 (ADR 0014 → 0017) | FastAPI REST(기존): 웹 프런트가 주 사용자면 |
| 실험 추적 (중) | **MLflow 3** (Apache-2.0, 모델 레지스트리 + `mlflow.langgraph.autolog()`) | Langfuse(MIT, 추적 전용이면 더 가벼움) · Phoenix(ELv2, OpenTelemetry 표준이면) |
| 실행 (낮음) | Docker Compose 프로필 + Makefile | kind(K8s): 4주 뒤 확장 과제 |

### 결정 14: 조사관 콘솔 UI (중요도: 중간) ✱ Streamlit에서 변경

처음 쓰는 이름 한 줄: **Next.js**는 React 위에 라우팅·서버 렌더링을 얹은 웹 앱 프레임워크. **shadcn/ui**는 복사해 쓰는 React 컴포넌트 모음(표, 패널, 다이얼로그). **NVL**은 Neo4j Browser·Bloom이 쓰는 그래프 그리기 라이브러리(React 래퍼 포함). **AG-UI**는 에이전트가 "지금 멈췄으니 사람이 결정해 달라"는 신호까지 화면으로 흘려보내는 표준 규약이고, **CopilotKit**은 그 React 쪽 구현.

| 기준 | **Next.js + shadcn + NVL + AG-UI** | Streamlit (v1) | Python 전용 (Reflex·Dash·Panel) | NeoDash |
|---|---|---|---|---|
| F10 경보 큐 표(정렬·필터·수백 행) | ◎ TanStack Table | △ 기본 표 | ○ | ○ |
| F10 근거 경로 그래프(클릭 확장) | ◎ NVL, Cytoscape.js로 교체 가능 | △ 정적 HTML 삽입 | △ | ○ 질의 카드 |
| F8 STR 초안 승인(interrupt를 화면 버튼으로) | ◎ AG-UI가 LangGraph interrupt를 표준 이벤트로 전달 | △ 폴링으로 흉내 | △ | ✕ |
| N1 근거 ID 클릭 → 거래·경로로 이동 | ◎ | △ | ○ | △ |
| C1 기간 | △ 3~4일 (v1은 1일) | ◎ | ○ | ◎ |
| C3 학습 | ◎ React는 써 봤으나 Next.js·AG-UI·NVL은 처음. 토스·카카오 공고 프런트 스택 | ✕ 이미 씀 | △ | ✕ |
| 완성도 인상 | ◎ 실무 도구에 가까움 | △ 내부 도구 느낌 | ○ | ○ |

- **선정**: Next.js(App Router, TypeScript) + shadcn/ui + TanStack Table + Neo4j NVL + CopilotKit(AG-UI). 백엔드는 LangGraph를 AG-UI Python 어댑터로 노출. 화면은 세 칸: 왼쪽 경보 큐(구간 색·점수 정렬), 가운데 근거 그래프, 오른쪽 에이전트 패널(근거 꾸러미 → STR 초안 → **승인/수정/반려** 버튼).
- **그래프 라이브러리 하위 결정**: NVL 1안(Neo4j 결과를 거의 그대로 그림). 레이아웃·스타일을 더 만지려면 Cytoscape.js(오픈소스 중 기능 최다). ReGraph·KeyLines·yFiles는 실제 AML 도구가 쓰는 상용 라이브러리라 문서 비교군으로만.
- **Streamlit이 나았을 조건**: 화면이 평가 결과 확인용이면. 1주차 내부 점검 화면을 Streamlit으로 두려 했으나 **만들지 않는다**(2026-12-10): 탐지가 돌기 전엔 보여 줄 경보·그래프가 없고, 핵심 학습 대상에서 뺀 기술에 버리는 코드를 쓰는 셈이다. 내부 점검은 `make features-smoke`·`features-count`·`tx-count`와 Trino 쿼리로 한다. 콘솔은 2~3주차에 Next.js로.
- **확인 필요**: CopilotKit 문서 중 FastAPI 경로에서는 interrupt 미지원이라는 페이지가 있다. LangGraph Server(또는 `langgraph dev`) 경로를 쓰고 PoC에서 interrupt 전달을 먼저 확인한다.
- **컷 라인**: AG-UI 연결이 막히면 승인 버튼은 REST 한 개(`POST /alerts/{id}/approve`)로 내리고, 에이전트 결과는 폴링으로 보여 준다. 콘솔 자체는 지킨다.

## 4. 선정 이유 검증

### Flink
- 요구사항 ✅ F2, N2, F3. 주제 교체 ✅: "늦게 온 거래까지 이벤트 시간으로 다시 묶어 24시간 창을 고친다"는 AML 특징 계산에서 나온 이유.
- 단순한 대안 ⚠️ 500만 건은 Python으로도 된다. 막히는 곳은 규모가 아니라 늦은 거래 재집계·상태 복구·원자적 커밋. 학습 비중(C3)이 큰 것을 숨기지 않는다. RisingWave가 메모리에서 더 유리하다는 것도 적는다.
- 면접 답변: "AML 특징은 계좌별 시간 창 집계라 거래가 늦게 오면 창을 다시 계산해야 합니다. Python 소비자로도 되지만 상태 복구와 늦은 데이터 처리를 직접 짜야 해서 Flink SQL을 썼고, 노트북이라 단일 TM으로 제한해 체크포인트 복구를 시험했습니다. 메모리가 더 빠듯했다면 RisingWave로 갔을 겁니다."

### Iceberg + Trino
- 요구사항 ✅ F3, N1, N4. 단순한 대안 ✅: DuckDB는 dart-kg에서 단일 쓰기 잠금 때문에 운영 규칙까지 만들었다. DuckLake는 Flink 커넥터가 확인되지 않는다.
- 면접 답변: "스트림이 쓰는 동안 학습과 조사가 같은 데이터를 읽어야 했고, 경보 당시 데이터를 다시 보여 줘야 했습니다. Iceberg 스냅샷과 시간 여행이 둘 다 풀어 줬습니다."

### Neo4j + GDS
- 요구사항 ✅ F4, F5. 단순한 대안 ✅: 순환 송금 3~6단계는 SQL 재귀 CTE 여러 번, Cypher는 가변 길이 경로 한 줄.
- 단점 대응: 커뮤니티판 4코어 제한은 HI-Small 규모에서 문제 안 됨(실측해서 적음).

### 탐지 모델 3종
- 요구사항 ✅ F6, N3, F4(귀납). 처음 이유 "Multi-GNN이 이 데이터용" → 수정: "새 계좌가 계속 들어오므로 **귀납형** GNN이어야 하고, 해석 가능한 특징 세트와 표 모델 기준선을 같은 평가에 올려 넘을 때만 채택한다."
- 면접 답변: "라벨 0.1%라 PR-AUC와 경보 예산 대비 재현율로 봤고, 시간 순 분할로 미래 정보 누출을 막았습니다. 기준선·해석 가능 특징·GNN 셋을 같은 평가에 올렸고 채택 규칙은 결과 전에 고정했습니다."

### Splink → LLM 캐스케이드 ✱
- 요구사항 ✅ F7, N1. 주제 교체 ✅: "제재 심사는 왜 같은 사람인지 설명해야 하고, 모든 쌍을 LLM에 보낼 수는 없다"는 제재 심사 고유 요구.
- 단순한 대안 ✅: Splink 단독으로 F7은 된다. 캐스케이드를 더한 이유는 2026 논문 두 편이 "규칙과 LLM이 다른 데서 틀린다"와 "캐스케이드가 정확도 유지·2배 빠름"을 보였기 때문이고, 그 주장을 **우리 데이터에서 재현**하는 것이 비교군 실험이다.
- 단점 대응: 음역은 둘 다 약하다 → 변형 유형별로 따로 재고 한계로 적는다.
- 면접 답변: "Splink로 전부 점수를 내고 확률 0.3~0.8 경계 쌍만 로컬 LLM에 물었습니다. 연준 연구의 캐스케이드 결과를 참고했고, 네 가지 방식의 정밀도·재현율·처리 시간을 한 표로 비교했습니다."

### LangGraph + 근거 계약 ✱
- 요구사항 ✅ F8, N1, N3. 단순한 대안 ✅: 분기(제재 일치), 반복(서브그래프 확장), 사람 승인이 있어 "검색 → 답변" 한 줄로는 안 된다.
- 처음 이유 "STR 초안을 쓴다" → 수정: "STR 초안의 **모든 문장을 근거 ID에 묶고 자동 검사**한다. 프레임워크보다 출력 계약과 검사 코드가 핵심이다."

### Text2Cypher
- 요구사항 ✅ F8. 기대치: 작은 모델 정확도가 낮다는 벤치마크를 먼저 인정하고, 검증 장치가 **틀린 질의를 얼마나 걸러내는지**를 결과로 삼는다. dart-kg에서 거절한 결정을 이번에는 측정으로 바꾼다.

### llama-server ✱
- 요구사항 ✅ N5, C2. 처음 이유(v1 vLLM) "폐쇄망 서빙 표준에 가깝다" → 주제 교체 테스트에서 **일반론**이라 실패, 게다가 C2(8GB)에 맞지 않았다. 수정: "8GB GPU에서 도구 호출이 실제로 되는 엔진을 쓰고, vLLM은 비교군으로 측정한다."
- 면접 답변: "폐쇄망 가정으로 로컬 서빙을 했고, 8GB에서는 llama.cpp 계열이 안정적이라 llama-server를 썼습니다. vLLM도 띄워 같은 요청으로 비교했고, 동시성이 필요한 환경이면 vLLM, 작은 GPU 단일 사용자면 llama.cpp라는 결론을 얻었습니다."

### MLflow
- 요구사항 ✅ N3. 모델 실험(F6)과 에이전트 trace(F8)를 한곳에. Langfuse가 추적만 보면 더 가볍지만 모델 레지스트리가 없다.

### MCP
- ~~요구사항 ✅ F9.~~ 단순한 대안 ⚠️ 화면 하나면 불필요 → 컷 라인 1순위. **2026-12-22 제거**(ADR 0017): 소비자 없음, 외부 클라이언트는 안전 규칙과 충돌.

## 5. 리스크와 백업

| 리스크 | 신호 | 백업 |
|---|---|---|
| Flink↔Iceberg↔Kafka 버전 불일치 | PoC 1일차 커밋 실패 | ① 검증된 조합 고정 ② Iceberg 쓰기는 PyIceberg 소비자로 |
| `stream` 프로필 메모리 초과 | 10GB 넘음, OOM | RisingWave로 교체(SQL 거의 동일), Redpanda |
| SeaweedFS/Garage Iceberg 비호환 | 쓰기·목록 오류 | 서로 교체 → 로컬 파일시스템 웨어하우스 |
| llama-server 도구 호출 불안정 | PoC P2 5/5 실패 | Qwen3-8B → 4B → Ollama |
| GNN이 기준선 못 넘음 | 3일 뒤 F1·PR-AUC 이하 | XGBoost + 해석 가능 특징으로 마감, 기록 남김 |
| ~~OpenSanctions Pairs 라이선스 제한~~ 해소: CC BY-NC 4.0, 비상업 학습 가능 | — | — |
| PyG GNN이 맥 MPS에서 느리거나 연산 미지원 | 1만 건 표본 1에폭이 CPU보다 느림 | `PYTORCH_ENABLE_MPS_FALLBACK=1` → 전부 CPU → 모델 축소. GNN은 3일 상한 유지 |
| 일정 초과 | 주말 점검 미달 | 컷 라인 순서대로 |

## 6. 일정 (4주, 2026-12-08 ~ 2027-01-04) — v1에서 바뀐 부분만 ✱

### 0주차 PoC (12/8~12/9)
| PoC | 통과 기준 |
|---|---|
| P1 Flink SQL → Iceberg(Lakekeeper+SeaweedFS) → Trino | 1만 건 재생, `count(*)` 일치, 재실행 중복 없음 |
| P2 ✱ llama-server + Qwen3.5-9B GGUF, JSON 도구 호출 | 5/5 성공, 응답 10초 이내 → 통과(`docs/runs/2026-12-08-llm-probe-mac.md`) |
| P3 메모리 실측 | 프로필별 RAM, Docker 할당량 확정. `stream` 10GB 초과면 RisingWave 시도 → 통과, stream 5.5GiB(`docs/runs/2026-12-08-memory-mac.md`) |

### 1주차 데이터·스트림·온톨로지
- IBM HI-Small EDA, 시간 분할 경계 확정 · ✱ OpenSanctions Pairs 내려받기·라이선스 확인·표본 추출
- 합성 KYC + 심은 변형 정답지 · Kafka 재생기 · Flink SQL 2개 · 온톨로지 v1(FIBO 일부, SHACL 10개)

### 2주차 그래프·탐지 기준선 — MVP
- 적재기(pySHACL → Neo4j MERGE) · 규칙 Cypher · GDS 특징
- ✱ 탐지 3종 평가: XGBoost / GARG식 특징 / (GNN은 3주차) — 채택 규칙과 평가 지표 고정. **주 표는 패턴별 사건 적중률@경보 예산**(ADR 0009, `eval/split.py`·`eval/hit_rate.py`)
- 세 구간 경계 결정(🟢 놓친 세탁 0), 근거 한 줄, 5% 재검토 큐
- ✱ 매칭 캐스케이드 4열 비교표
- ✱ Next.js 콘솔 1차: 경보 큐 표 + NVL 근거 그래프 (승인 패널은 3주차). 1주차 내부 점검 화면은 만들지 않고 make 타깃·Trino 쿼리로 대신(결정 14)
- ✱ PoC P4(2주차 초): `langgraph dev` + AG-UI 어댑터 + CopilotKit에서 interrupt 신호가 화면에 도착하는지 확인

### 3주차 GNN·에이전트
- ✱ 귀납형 GNN(GraphSAGE+ 참고) vs 기준선, 3일 상한
- LangGraph 흐름 + ✱ 근거 꾸러미·인용 출력 계약·자동 검사·반사실 점검 · 사람 승인 interrupt
- ✱ STR 3중 지표 자동 산출(`eval/str_metrics.py`): 인용 유효율·증거 지지율·반사실 충실도. 논문 0.98/0.88/0.76과 비교(ADR 0009)
- 템플릿 vs Text2Cypher(검증 장치 5개) · MLflow trace
- ✱ 콘솔 2차: 에이전트 패널(근거 꾸러미 → STR 초안 → 승인/수정/반려), 근거 ID 클릭 → 그래프·거래로 이동

### 4주차 평가·마무리
- ~~MCP 서버, Claude Desktop 시연~~ (ADR 0017로 제거)
- 평가: 질문 40개, STR 20건 사람 채점(+3중 지표 자동), 지연 측정, Flink 복구·Neo4j 재생성. `make eval` 한 번으로 표 전부 재생성(ADR 0009)
- ✱ 선택 과제(남으면): vllm-metal 비교, Tide 데이터 일반화 점검, Kafka share group 경보 큐
- README, `docs/decisions/`, 포트폴리오

### 컷 라인
1. ~~MCP~~(제거됨, ADR 0017) → 2. AG-UI(REST 승인 버튼으로) → 3. Text2Cypher(템플릿만) → 4. GNN(기준선+해석 특징으로 마감) → 5. 캐스케이드의 LLM 단계(Splink만)

2주차 MVP(스트림 → 그래프 → 탐지 → 근거 화면)는 지킨다.

## 작업 방식 메모

새 기술을 처음 쓰는 단계마다 코드 전에 **그 기술이 무엇이고 여기서 어떻게 쓰이는지** 쉽게 설명한다. 쓰는 시점에 하나씩. 이 문서의 "처음 쓰는 이름 한 줄"은 선택을 읽기 위한 최소 설명이고, 본 설명은 그 단계에서 한다.

## 다음에 할 일

P1(Flink SQL → Iceberg → Trino) 최소 `docker-compose.yml`과 Flink SQL 스크립트. 시작할 때 Kafka와 Flink부터 설명한다.

## 7. 열린 항목 정리 (2026-12-07, 맥북 없이 확인한 것)

| 항목 | 결과 | 반영 |
|---|---|---|
| OpenSanctions Pairs 라이선스 | CC BY-NC 4.0 (HF 카드·논문 본문). 비상업 학습 가능. v1 스냅샷은 2025-12-09 고정판 | C5 해소. 1차 정답지로 확정 |
| GATv2 논문(2609.37155) | 실재. HI-Small, 시간 분할, AUPRC 64.85%, F1 68.42%, XGBoost 기준선 38.46% | 결정 5 비교표 갱신. 우리 기준선 목표치의 참고선 |
| Flink ↔ Iceberg 버전 | Iceberg 다중 엔진 표: Flink 2.1은 Iceberg 1.11.0부터, `iceberg-flink-runtime-2.1`. 공식 예시도 Flink 2.1 + Iceberg 1.11 | Flink 2.1.0-scala_2.12-java17 + Iceberg 1.11.x로 고정 |
| Docker 이미지 arm64 | 전부 arm64 매니페스트 있음 | 맥에서 에뮬레이션 없이 실행 |
| vLLM 비교군(맥) | vLLM 코어는 맥 미지원. 공식 플러그인 `vllm-metal`(Docker가 만들어 vLLM 프로젝트에 기부, MLX+Metal) 있음. 1B 모델에서 llama.cpp가 1.2~1.3배 빠르다는 측정 | 비교군을 vllm-metal로 유지. 4주차 선택 과제 |
| llama.cpp 맥 성능 | Qwen3.5-9B Q4_K_M: M4 24GB 급에서 20 tok/s 안팎, M3 Ultra 78 tok/s. M6 Pro는 그 사이로 추정. MTP 투기 디코딩은 Metal에서 손해 | P2 통과 기준(10초) 충분. MTP 끄기 |
| PyG on MPS | 2026 1차 자료 없음. PyG 2.3+는 torch_scatter 없이 순수 torch로 동작. PyTorch MPS 폴백 환경변수 있음 | 리스크 표에 추가. 1만 건 표본 측정 뒤 결정 |
| CopilotKit interrupt | 미확인 (실행 필요) | PoC P4 유지 |

## 출처

2026 논문·데이터
- 설명 가능한 AML 분류(근거 꾸러미·출력 계약·반사실): https://arxiv.org/abs/2604.19755
- Co-Investigator AI (다중 에이전트 SAR 서술): https://arxiv.org/html/2509.08380v1
- 공개 구현 "모델은 읽고 코드가 결정": https://github.com/sbolla-ai/aml-alert-agent
- OpenSanctions Pairs (LLM 98.9% vs 규칙 91.3%): https://arxiv.org/abs/2603.11051 · https://neurips.cc/virtual/2026/poster/139718
- 연준, 제재 심사 LLM 캐스케이드: https://www.federalreserve.gov/econres/feds/can-llms-improve-sanctions-screening-in-the-financial-system-evidence-from-a-fuzzy-matching-assessment.htm
- OpenSanctions 실무 글(LLM은 매칭 뒤 단계): https://www.opensanctions.org/articles/2026-05-12-llms-screening/
- 설명 가능 GATv2, HI-Small AUPRC 64.85%: https://arxiv.org/abs/2609.37155 (확인 완료)
- 귀납적 GraphSAGE+ (IBM): https://www.researchgate.net/publication/399666883_A_Scalable_Inductive_Graph_Neural_Network_for_Money_Laundering_Detection
- GARG-AML 해석 가능 집금·분산 특징: https://arxiv.org/pdf/2506.04292
- TCEE 시계열 기반 모델 간선 특징(ICAIF '26): https://www.researchgate.net/publication/416527063_Leveraging_Time-Series_Foundation_Models_for_Financial_Crime_Detection
- Tide AML 데이터 생성기: https://arxiv.org/abs/2603.01863
- IBM AML 데이터: https://github.com/IBM/AML-Data · https://arxiv.org/abs/2306.16424
- CypherBench(10B 미만 20% 미만): https://arxiv.org/html/2412.18702v2 · NGDBench: https://arxiv.org/html/2603.05529v1 · PIPE-Cypher: https://arxiv.org/html/2606.08481

기술 현황
- Kafka 4.2 Queues 정식, 4.3 릴리스: https://kafka.apache.org/blog/ · https://kafka.apache.org/43/getting-started/upgrade/
- RisingWave vs Flink(벤더 글): https://risingwave.com/blog/apache-flink-vs-risingwave-comparison-2026/
- DuckLake 1.0: https://sanj.dev/post/ducklake-vs-iceberg-lakehouse-format-2026/ · https://www.thoughtworks.com/radar/platforms/ducklake
- GDS 커뮤니티판 범위: https://neo4j.com/docs/graph-data-science/current/introduction/ · 4코어 제한(경쟁사 글): https://memgraph.com/blog/neo4j-vs-memgraph
- 그래프 DB 지연 벤치(2026-04): https://aimultiple.com/graph-databases
- 8GB에서 llama.cpp vs vLLM: https://dev.to/sikamikanikobg/vllm-vs-llamacpp-vs-ollama-what-happens-when-your-model-doesnt-fit-in-24gb-vram-56eb · https://developers.redhat.com/articles/2026/06/15/llamacpp-vs-vllm-choosing-right-local-llm-inference-engine
- 8GB 도구 호출 모델(Qwen3.5-9B Q4_K_M 6.6GB): https://llmrun.dev/use/tool-use?vram=8 · https://www.docker.com/blog/local-llm-tool-calling-a-practical-evaluation/
- 에이전트 프레임워크 HITL 비교: https://langchain.com/resources/ai-agent-frameworks · https://www.arcade.dev/blog/how-to-choose-the-best-agentic-framework-part-1-human-in-the-loop
- 추적 도구 라이선스·비교: https://mlflow.org/articles/best-open-source-llm-tracing-tools-2026/ · https://dev.to/gabrielanhaia/langfuse-vs-langsmith-vs-phoenix-vs-braintrust-the-honest-2026-comparison-253p
- MinIO 유지보수 모드: https://infoq.com/news/2025/12/minio-s3-api-alternatives/
- AG-UI interrupt 규약·LangGraph 어댑터: https://docs.ag-ui.com/concepts/interrupts.md · https://docs.langchain.com/oss/python/deepagents/ag-ui · CopilotKit useInterrupt: https://docs.showcase.copilotkit.ai/langgraph-python/human-in-the-loop/useInterrupt
- 그래프 시각화 라이브러리 비교(NVL·Cytoscape.js·Sigma.js·ReGraph): https://neo4j.com/blog/developer/neo4j-graph-visualization-tools/ · https://www.getgalaxy.io/blog/top-sigmajs-alternatives-2025
- Iceberg·Flink 지원표: https://iceberg.apache.org/multi-engine-support/
- OpenSanctions Pairs 라이선스: https://huggingface.co/datasets/sanctions-er-anon/opensanctions_pairs · https://arxiv.org/abs/2603.11051 · https://www.opensanctions.org/docs/opensource/pairs/
- Iceberg 다중 엔진 지원표(Flink 2.1): https://iceberg.apache.org/multi-engine-support/ · https://iceberg.apache.org/releases/
- vllm-metal: https://vllm.ai/blog/2026-09-22-vllm-metal-v0-28-0 · https://docs.vllm.ai/projects/vllm-metal · https://www.docker.com/blog/docker-model-runner-vllm-metal-macos/
- llama.cpp Apple Silicon 튜닝·Qwen3.5-9B 수치: https://medium.com/@michael.hannecke/tuning-llama-server-on-apple-silicon-9b3e778ab100 · https://llmcheck.net/models/qwen-35-9b-on-m3-ultra/ · https://huggingface.co/Qwen/Qwen3.5-9B/discussions/56
- PyTorch MPS: https://docs.pytorch.org/docs/main/notes/mps.html · https://developer.apple.com/metal/pytorch
