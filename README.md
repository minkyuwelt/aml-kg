# aml-kg — AML 경보 분류·조사 보조 에이전트

> 은행 AML 조사관에게 쏟아지는 경보를 점수와 근거로 🟢 자동 종결 / 🟡 조사관 검토 / 🔴 우선 검토로 나누고,
> 조사관이 경보를 열면 에이전트가 근거를 모아 STR(의심거래보고) 초안까지 쓴다. 신고 결정은 사람이 한다.

- 문제 정의: [`docs/problem-definition.md`](docs/problem-definition.md)
- 기술 선정·일정: [`docs/tech-stack.md`](docs/tech-stack.md)
- 결정 기록: [`docs/decisions/`](docs/decisions/)

설계 원칙 한 줄: **모델은 읽고, 코드가 결정하고, 사람이 승인한다.**

## 작업 방식

| 역할 | 어디서 | 무엇을 |
|---|---|---|
| Claude Code (클라우드 세션) | GitHub 저장소에 push | 코드·문서 작성, 브랜치·PR |
| 민규 (VS Code 터미널, MacBook Pro M6 32GB) | `git pull` 뒤 로컬 실행 | Docker Compose, llama-server(Metal), 실측, 결과 보고 |

흐름: Claude가 브랜치에 push → 민규가 `git pull` → VS Code 터미널에서 `make ...` 실행 → 결과(로그·숫자)를 대화에 붙임 → 다음 단계.

## 폴더

```
docs/            문제 정의, 기술 선정, 결정 기록(ADR)
infra/           docker-compose.yml, 프로필별 서비스 설정, Flink SQL
src/aml_kg/      파이썬 패키지 (재생기, 적재기, 탐지, 매칭, 에이전트, MCP)
console/         Next.js 조사관 콘솔 (2주차부터)
scripts/         일회성 스크립트 (데이터 내려받기, 평가 실행)
data/            원본·중간 데이터 (git에 올리지 않음)
```

## 로컬 준비물 (MacBook Pro, Apple Silicon)

- Homebrew + git
- Docker Desktop(또는 OrbStack), Docker에 메모리 16GB 이상 할당
- Python 3.12 + [uv](https://docs.astral.sh/uv/) (파이썬 패키지·가상환경 관리 도구. `pip`+`venv`를 하나로 합친 빠른 버전)
- Node.js 22 LTS (콘솔용, 2주차부터)
- llama.cpp (`brew install llama.cpp`). 맥의 Docker는 GPU(Metal)를 못 쓰므로 llama-server만 Docker 밖에서 직접 띄운다.

```bash
# 저장소 받기
git clone <저장소 URL> && cd aml-kg

# 파이썬 환경
uv sync

# 상태 확인
make check
```

## 진행 상태

- [x] 문제 정의, 기술 선정 (12/7)
- [ ] PoC P1: Flink SQL → Iceberg(Lakekeeper + SeaweedFS) → Trino
- [ ] PoC P2: llama-server + Qwen3.5-9B 도구 호출
- [ ] PoC P3: 프로필별 메모리 실측
- [ ] 1주차 데이터·스트림·온톨로지
- [ ] 2주차 그래프·탐지 기준선 (MVP)
- [ ] 3주차 GNN·에이전트
- [ ] 4주차 MCP·평가·마무리

## 데이터와 라이선스

- IBM AML 합성 거래 데이터 (Kaggle, CDLA-Sharing-1.0)
- OpenSanctions (비상업 무료), OpenSanctions Pairs (라이선스 확인 예정)
- 실제 고객 데이터는 쓰지 않는다. 합성 데이터에서 동작과 숫자를 보고하는 데까지가 범위다.
