# 0017. MCP 서버 제거: 조사 도구 5개는 내부 함수로만 둔다
2026-12-22 · 채택 · ADR 0014 6항을 대체

## 상황
ADR 0014는 조사 도구 5개(`get_alert`, `get_neighbors`, `check_sanctions`, `run_cypher_readonly`,
`save_str_draft`)를 MCP(Model Context Protocol: AI 클라이언트가 외부 도구를 부르는 표준 규격) 서버로도
공개했다(#55, `make mcp`). 요구사항 F9 "외부 AI 클라이언트에서도 같은 도구"가 근거였다. 3주차에 와서
"왜 표준 규격으로 공개했나"에 답하려고 보니 F9는 기술 선정 때 스스로 넣은 요구사항이고, 계획 문서도
"화면 하나면 불필요 → 컷 라인 1순위"라고 적어 두었다.

## 결정
1. `src/aml_kg/mcp/`, `make mcp`, `aml-mcp` 스크립트, `mcp>=2` 의존성, MCP 테스트를 지운다.
2. 도구 5개는 `agent/tools.py` 함수로만 남는다. LangGraph 순서도(ADR 0015)가 유일한 호출자다.
3. import 방향은 replay → lake → graph → detect/match → agent 로 끝난다.
4. 요구사항 F9는 철회한다(`docs/tech-stack.md`에 취소선).

## 이유
- **소비자가 없다.** LangGraph는 함수를 직접 부르고, 조사관 콘솔(4주차)은 `alerts`·`str_drafts` 표를
  REST로 읽는다. MCP를 부르는 코드가 저장소 안에 하나도 없었다.
- **안전 규칙과 충돌한다.** MCP 클라이언트로 상정한 Claude Desktop은 외부 모델이다. 도구 결과(거래·이웃
  계좌)가 외부로 나가는 경로를 여는 셈이라 "외부 LLM에 거래·KYC 전송 금지"(`.claude/rules/safety.md`)와
  어긋난다. 합성 데이터라 시연은 가능했겠지만, 실제 은행이면 못 쓰는 기능을 포트폴리오에 넣는 꼴이다.
- **경계 강제는 함수 모듈로 충분하다.** "에이전트가 데이터에 닿는 문은 5개뿐"이라는 경계는 호출자가
  LangGraph 하나인 지금 `agent/tools.py` 하나로 똑같이 지켜진다.
- 비용 대비: 지우는 것은 59줄·테스트 1개·의존성 1개. 다시 붙이는 비용도 같다.

## 탈락 후보와 그쪽이 나았을 조건 (MCP 유지)
- 조사관이 실제로 쓰는 **로컬** AI 클라이언트(맥의 llama-server를 쓰는 것)가 생겨 콘솔 밖에서 같은
  도구로 추가 질문을 해야 할 때.
- 순서도 엔진을 둘 이상 붙여 도구를 공유해야 할 때(LangGraph 외 Pydantic AI 등 비교 실험).
- 그때는 `agent/tools.py` 함수에 `@tool` 데코레이터를 얹는 서버 파일 하나(#55의 `server.py`)를 되살린다.

## 포트폴리오에 적을 문장
"MCP로 도구를 공개했다가, 소비 클라이언트가 LangGraph 하나뿐이고 외부 클라이언트는 데이터 반출 규칙과
충돌해 제거했다. 도구 경계(함수 5개)는 그대로 유지했다."

## 결과·확인 방법
- `make verify` 통과, `uv run python -c "import aml_kg.mcp"`가 ModuleNotFoundError. `uv.lock`에서 mcp 패키지가 빠짐.
