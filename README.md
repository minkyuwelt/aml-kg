# aml-kg — AML 경보 분류·조사 보조 에이전트

> 은행 AML(자금세탁방지) 조사관에게 쏟아지는 경보를 점수와 근거로 **🟢 자동 종결 / 🟡 조사관 검토 / 🔴 우선 검토**로 나누고,
> 조사관이 경보를 열면 에이전트가 근거를 모아 **STR(의심거래보고) 초안**까지 쓴다. 신고 결정은 사람이 한다.

설계 원칙 한 줄: **모델은 읽고, 코드가 결정하고, 사람이 승인한다.**
개인 프로젝트 · 4주(2026-12-08 ~ 2027-01-04) · 합성 데이터 · 학습·포트폴리오 목적

## 왜 이 문제인가

조사관은 매일 수십~수백 건의 경보를 받지만, 경보에는 "계좌 X, 규칙 R-07" 한 줄뿐이다. 판단하려면 거래·KYC·제재·법인 시스템 네 개를 오가며 건당 20~40분을 쓰고, 10건 중 9건은 정상으로 닫는다. 규칙은 거래 한 건씩만 보기 때문에 **돈이 어디서 와서 어디로 갔는지**(관계)를 못 본다. 이 프로젝트는 관계를 그래프로 보고, 볼 필요 없는 경보는 근거를 남기고 자동으로 닫고, 봐야 할 경보는 근거를 미리 모아 준다.

자세한 문제 정의와 성공 기준은 [`docs/problem-definition.md`](docs/problem-definition.md).

## 데이터 아키텍처

```mermaid
flowchart LR
  CSV[(IBM AML CSV)] --> RP[재생기] --> K[(Kafka)]
  K --> FL[Flink SQL] --> IC[(Iceberg<br/>SeaweedFS+Lakekeeper)] --> TR[Trino]
  FL -->|계좌별 시간 창| K
  K --> LD[적재기<br/>SHACL 검사] --> NE[(Neo4j + GDS)]
  OS[(OpenSanctions)] --> SP[Splink → LLM<br/>제재 매칭] --> NE
  NE & TR --> MD[XGBoost / GNN<br/>점수] --> TI[🟢🟡🔴<br/>코드가 분류] --> UI[조사관 콘솔<br/>Next.js]
  UI --> AG[LangGraph 에이전트<br/>근거 꾸러미 → STR 초안 → 승인]
  AG <--> LL[llama-server<br/>로컬 LLM]
  AG --> MCP[MCP 서버]
```

거래 한 건의 여정을 한 줄로 쓰면: **CSV → Kafka(벨트) → Flink(작업자) → Iceberg(원본 창고)와 Neo4j(관계도) → 특징·매칭 → 점수 → 코드가 세 구간으로 → 조사관이 여는 건만 에이전트가 근거를 모아 초안 → 사람이 승인.**

| 기술 | 역할 한 줄 |
|---|---|
| Kafka 4.3 | 거래를 순서대로 흘려보내는 벨트. 여러 소비자가 각자 읽음 |
| Flink 2.1 SQL | 흐르는 거래를 멈추지 않고 처리. 원본 보관 + 24시간 창 집계 |
| Iceberg + SeaweedFS + Lakekeeper + Trino | 파일 선반 + 테이블 장부 + 장부 서버 + SQL 조회. 시점 복원 가능 |
| FIBO / SHACL | 계좌·고객·법인의 정의와 제약. 그래프 적재 전 검문소 |
| Neo4j + GDS | 관계를 점·선으로 저장, 순환·집금·분산 경로 탐색, 커뮤니티·중심성 |
| Splink → 로컬 LLM | 제재 명단 이름 매칭. 확률로 거르고 애매한 쌍만 LLM 판정 |
| XGBoost → PyG GNN | 경보 점수. 기준선 vs 도전, GNN은 기준선을 넘을 때만 채택 |
| LangGraph + llama-server | 조사 흐름(근거 수집 → 초안 → 사람 승인 interrupt), 로컬 LLM |
| MLflow 3 | 모델 실험과 에이전트 trace 기록 |
| Next.js + AG-UI, MCP | 조사관 콘솔(경보 큐·그래프·승인 버튼), 외부 AI용 도구 공개 |

단계별 입출력, 메시지·테이블·그래프 스키마, 근거 꾸러미 형식은 [`docs/architecture.md`](docs/architecture.md). 기술을 고른 이유와 비교군은 [`docs/tech-stack.md`](docs/tech-stack.md).

## 안전 설계

- 🟢 자동 종결은 평가 세트에서 **놓친 세탁 0건**인 점수 구간에서만 켜고, 경계는 LLM이 아니라 코드가 정한다. 자동 종결 건의 5%는 조사관 큐로 되돌려 재검토한다.
- STR 초안의 모든 문장에는 근거 ID가 붙고, 없으면 자동 검사에서 걸린다. 제출 기능은 만들지 않는다.
- 세탁 정답 라벨은 학습·평가에서만 쓰고 조사관 화면과 에이전트에는 주지 않는다.

## 저장소 구조

```
CLAUDE.md            Claude Code 작업 규칙 진입점
.claude/rules/       영역별 규칙 (workflow, python, infra, docs, safety, long-jobs)
.claude/settings.json 훅(저장 시 ruff·compose 검사), 허용 명령
docs/
  problem-definition.md   문제 정의, 성공 기준, 주제 확정 검토
  tech-stack.md           기술 선정 v2.1, 비교군, 일정, 컷 라인
  architecture.md         데이터 아키텍처, 계약(메시지·테이블·그래프)
  workflow.md             작업 방식(하네스)
  decisions/              결정 기록 ADR
  runs/                   실측 기록 (숫자의 출처)
infra/               docker-compose.yml(프로필), 서비스 설정, Flink SQL
src/aml_kg/          replay / lake / graph / match / detect / agent / mcp / eval
scripts/             CLI 스크립트, 환경 점검, 훅
tests/               pytest (integration 마커는 서비스 필요)
console/             Next.js 조사관 콘솔 (2주차부터)
data/                원본·중간 데이터 (git 제외)
```

## 작업 방식

| 누가 | 어디서 | 무엇을 |
|---|---|---|
| Claude Code | 클라우드 세션 → GitHub | 설명, 코드·문서, `make verify`, Docker 서비스 실제 기동 확인, 브랜치·PR |
| 민규 | MacBook Pro M6 32GB, VS Code 터미널 | `git pull`, `make …`, GPU·메모리 실측, 사람 채점, 결정 |

한 단계는 "설명 → 코드 → 검증 → push → 맥에서 실행 → 결과 기록" 순서로 돈다. 자세한 규칙과 보고 양식은 [`docs/workflow.md`](docs/workflow.md).

## 시작하기 (맥, Apple Silicon)

준비물: Homebrew, git, Docker Desktop(메모리 16GB 할당), uv, Node 22, llama.cpp.

```bash
brew install git uv node@22 llama.cpp
```

```bash
git clone https://github.com/minkyuwelt/aml-kg.git && cd aml-kg
```

```bash
uv sync --all-extras
```

```bash
make check
```

모두 ✔이면 준비 끝. 서비스는 프로필 단위로 켠다.

```bash
make up P=stream
```

| 명령 | 뜻 |
|---|---|
| `make help` | 명령 목록 |
| `make check` | 준비물·메모리·디스크 확인 |
| `make up P=<프로필>` / `make down` | 프로필 켜기 / 전부 끄기(볼륨 유지) |
| `make ps` / `make logs S=<서비스>` / `make mem` | 상태 / 로그 / 컨테이너 메모리 |
| `make verify` | ruff + pytest + compose 문법 (커밋 전) |
| `make kafka-smoke` | Kafka 송수신 점검 |

프로필별 서비스·포트·점검 명령은 [`infra/README.md`](infra/README.md).

## 진행 상태

- [x] 문제 정의, 주제 확정, 기술 선정 v2.1 (12/7)
- [x] 작업 하네스(규칙·훅·검증·문서) (12/7)
- [ ] PoC P1: Kafka ✅(브랜치) → Flink SQL → Iceberg(Lakekeeper + SeaweedFS) → Trino
- [ ] PoC P2: llama-server + Qwen3.5-9B 도구 호출 5/5
- [ ] PoC P3: 프로필별 메모리 실측
- [ ] 1주차 데이터·스트림·온톨로지 (주제 변경 창 12/14)
- [ ] 2주차 그래프·탐지 기준선 (MVP)
- [ ] 3주차 GNN·에이전트·콘솔
- [ ] 4주차 MCP·평가·마무리

## 데이터와 라이선스

| 데이터 | 라이선스 | 용도 |
|---|---|---|
| IBM AML 합성 거래 (Kaggle) | CDLA-Sharing-1.0 | 거래 원천, 세탁 라벨 |
| OpenSanctions | CC BY-NC 4.0 | 제재 명단 |
| OpenSanctions Pairs | CC BY-NC 4.0 | 매칭 정답지 |
| FIBO | MIT | 온톨로지 용어 |

실제 고객 데이터는 쓰지 않는다. 결과는 "합성 데이터에서 이 구조가 동작하고 이 숫자가 나왔다"까지만 주장한다.
