# 0014. 조사 도구 5개와 근거 꾸러미 (에이전트 1단계)

날짜: 2026-12-22 · 상태: 채택 · 참고: docs/tech-stack.md 결정 7, docs/architecture.md 5.4, `.claude/rules/safety.md`

> 6항(MCP 공개)은 → 0017로 대체. 도구 5개 자체와 나머지 항은 유효.

## 상황
탐지 모델(xgb_gnn, ADR 0013)이 경보를 내면 조사관이 "왜 경보인가"를 모은다. 3주차는 이 조사를 돕는 에이전트다.
원칙은 "모델은 읽고, 코드가 결정하고, 사람이 승인한다": LLM이 DB를 직접 뒤지거나 STR을 제출하면 안 되고,
코드가 만든 사실(근거)만 읽고 문장마다 출처를 달아야 한다. 그러려면 "코드가 사실을 만드는 창구"(도구)와
"사실의 모양"(근거 꾸러미)을 LangGraph 순서도보다 먼저 고정해야 한다.

## 결정
1. **도구 6개(처음 5개 + `match_patterns`, 2026-12-22 추가), 전부 `Fact(id, type, text)` 목록을 돌려주고 비면 예외.** 쓰기는 `save_str_draft`뿐이다.

| 도구 | 입력 | 돌려주는 근거 id |
|---|---|---|
| `get_alert` | 계좌, 날짜, (모델) | `alert:계좌:날짜` 점수·구간, `feat:계좌:날짜` 그날 특징 10열 한 줄, `feat:…#열` 기여 열 |
| `match_patterns` | 계좌, 날짜 | `rule:규칙:계좌:날짜` 규칙 Cypher 4개(ADR 0016) 중 그날 걸린 것, 조건 문장·관련 거래 수. 없으면 `acct:계좌` "걸린 것 없음" |
| `get_neighbors` | 계좌, hops 1~2, limit | `tx:거래ID`(시각, 보낸→받은, 금액, 통화) · `acct:계좌`(은행, 주체, pagerank). 금액 큰 순 |
| `check_sanctions` | 계좌 | `sanction:엔티티ID`(완전 일치: 명단 이름·종류, 생년·국적 일치 여부 / 확률 매치: 확률·항목별 가중치, ADR 0019) 또는 `acct:계좌` "완전 일치 없음, 확률 매치 없음" |
| `run_cypher_readonly` | Cypher, limit≤200 | `cypher:쿼리해시:행번호` 행 JSON. `MATCH` 시작·쓰기 단어 금지 |
| `save_str_draft` | 계좌, 날짜, 본문, 인용 id | `str:초안ID`. 문장마다 `[id]` 없거나 모르는 id면 저장 안 하고 예외 |

2. **근거 id는 `종류:키` 한 가지 문법.** `alert`, `feat`, `rule`, `tx`, `acct`, `sanction`, `cypher`, `str`. 인용 검사는 `[종류:키]` 정규식 하나로
   한다(`agent/facts.py`). 문장 나누기는 `.!?。` 뒤 공백 또는 줄바꿈.
3. **제재 대조는 정규화(공백 정리·대소문자) 뒤 완전 일치 먼저.** 완전 일치도 "생년·국적 일치 여부"를 사실에 같이 적어 LLM이
   동명이인을 단정하지 않게 한다. → 완전 일치가 없으면 `aml.name_matches`의 확률 ≥ 0.5 행을 설명과 함께 넣는다(ADR 0019로 확장).
4. **`run_cypher_readonly`는 기본 조사 경로 밖.** 조사관 추가 질문·외부 MCP 클라이언트용. 가드는 "`MATCH`로 시작 + 쓰기 단어
   (CREATE/MERGE/SET/DELETE/REMOVE/DROP/CALL/LOAD/FOREACH/DETACH/ALTER/GRANT) 없음 + LIMIT 강제" 세 겹이다. Neo4j 읽기 전용
   사용자는 4주차에 추가한다(지금은 가드가 유일한 벽이라는 점을 기록).
5. **STR 초안 표 `aml.str_drafts`**: `draft_id, account, alert_date, body, cited_ids, status, created_at`. `status`는 `draft|approved|rejected`
   뿐, 제출 열·제출 함수 없음(safety). `draft_id`는 계좌·날짜·본문 해시라 같은 초안을 두 번 저장해도 한 행.
6. ~~**공개는 MCP Python SDK 2.x `MCPServer`(stdio)** 하나.~~ → **0017로 대체(MCP 제거)**. LangGraph 순서도도 같은 `agent/tools.py` 함수를 부른다(두 경로가 한 구현).
7. **라벨 금지.** `agent/`는 `eval.*`·`detect/labels.py`를 import하지 않는다(테스트 아님, 규칙 파일로 고정).

## 이유
- `match_patterns`를 넣은 이유: 모델 점수(`alert`)는 "얼마나"만 말하고 "어떤 모양이라서"는 못 말한다. 규칙 적중은 코드가
  정한 조건(ADR 0016)이라 조사관이 바로 검증할 수 있는 사실이고, 초안이 패턴을 인용할 수 있게 된다. 읽는 곳은 `aml.alerts`의
  `model="rules"` 행뿐이라 라벨에 닿지 않는다. 규칙 Cypher를 조사 때마다 다시 돌리지 않는다(CYCLE 17분, `docs/runs/2026-12-22-rules-mac.md`).
- id 문법을 하나로 두면 인용 검사·화면 표시·MCP 응답이 모두 같은 코드를 쓴다. 5.4의 초안 형식(`path:1`, `match:7`)은 종류별
  자유 형식이라 검사기가 복잡해져 버렸다.
- 도구가 "사실"만 돌려주고 판단 문장을 넣지 않아야 LLM 초안의 모든 주장이 사실에 기대게 된다. 그래서 `get_alert`도 "의심"이 아니라
  점수·건수·금액만 적는다.
- 읽기 IO와 "사실 만들기"를 함수로 나눠 외부 서비스 없이 모양을 테스트한다(`tests/test_agent_tools.py`, 8개).

## 탈락 후보와 그쪽이 나았을 조건
- **도구를 LangGraph 노드 안에 바로 구현**: 조사관 콘솔·외부 클라이언트가 같은 도구를 쓸 일이 없다면 더 짧았다.
- **FastAPI REST로 공개**: 웹 프런트(4주차 Next.js)가 주 사용자면 REST가 자연스럽다. 콘솔은 MCP 대신 LangGraph 결과를 읽으므로
  지금은 MCP만 둔다.
- **mcp 1.x `FastMCP`**: uv.lock이 2.3.0을 잡고 있고 2.x에서 이름이 `MCPServer`로 바뀌었다. 1.x 고정(`mcp<2`)은 문서·예제가
  2.x로 넘어가는 중이라 득이 없다.
- **제재 대조에 Splink 바로 적용**: 당시엔 4주차 후보로 미뤘다. 3주차에 ADR 0019로 적용했다(완전 일치로는 심은 300명이 0명).

## 결과·확인 방법
- `make verify` 통과(테스트 91개). 맥: `make agent-check A=<계좌> D=<날짜>` → 사실 표(`alert`, `features`, `transaction`, `account`,
  `sanctions`)와 "OK". `make mcp`로 stdio 서버가 뜨고 도구 5개를 광고한다(`tests/test_agent_tools.py::test_mcp_server_exposes_five_tools`).
- 다음 PR: LangGraph 순서도(`agent/graph.py`) — get_alert → get_neighbors → check_sanctions → LLM 초안 → save_str_draft →
  승인 interrupt → status 갱신.
