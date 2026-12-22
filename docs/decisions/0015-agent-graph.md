# 0015. 조사 순서도: LangGraph로 도구 → 초안 → 인용 검사 → 사람 승인

날짜: 2026-12-22 · 상태: 채택 · 참고: ADR 0014(도구·근거 꾸러미), docs/tech-stack.md 결정 7, `.claude/rules/safety.md`

## 상황
도구 5개가 사실(Fact)을 만들고(ADR 0014), 맥 llama-server(Qwen3.5-9B)가 인용 초안을 쓸 수 있음은 PoC에서 확인했다.
남은 것은 "어떤 순서로 부르고, 검사에 떨어지면 어떻게 하고, 사람은 어디서 멈춰 세우나"를 코드로 고정하는 일이다.
원칙 "모델은 읽고, 코드가 결정하고, 사람이 승인한다"에서 **결정**과 **승인**이 이 순서도다.

## 결정
1. **노드 5개 직선 + 되돌아가기 하나.** `gather`(get_alert → get_neighbors → check_sanctions) → `draft`(LLM) → `check`(인용 검사)
   → `save`(`save_str_draft`, status=draft) → `approve`(사람). `check`가 떨어지면 거부 사유를 프롬프트에 붙여 `draft`로 돌아간다.
   **최대 3번**(`MAX_TRIES`). 끝내 떨어지면 `status=failed`로 끝나고 아무것도 저장하지 않는다.
2. **사람 승인은 LangGraph `interrupt`.** `approve` 노드에서 초안 id·본문을 들고 멈추고, `Command(resume="approved"|"rejected")`로
   이어간다. 스레드 id는 `계좌|날짜`라 같은 경보는 같은 대화로 이어진다. 체크포인터는 지금 메모리(`InMemorySaver`)다. 콘솔(4주차)이
   붙으면 SQLite 체크포인터로 바꾼다.
3. **승인·반려는 `decide_str_draft`가 `str_drafts.status`와 `decided_at`만 바꾼다.** 제출 함수 없음(safety). `rejected`도 행을 남긴다
   (왜 반려했는지는 4주차 콘솔에서 사유 열 추가).
4. **LLM 입력은 근거 꾸러미 텍스트뿐.** `agent/llm.py`의 프롬프트는 "- [id] 내용" 줄과 규칙 4문장이고, 라벨·KYC 원문·외부 LLM은
   없다(llama-server `settings.llm_base_url`, 생각 끄기 `enable_thinking=False`, 600 토큰).
5. **외부 의존은 `Deps`로 주입.** `gather, draft, save, decide, prompt` 다섯 함수. 테스트는 가짜 LLM(정해진 문자열)으로 "통과 → 멈춤
   → 반려 기록", "인용 빠진 초안 → 재시도 프롬프트에 사유 포함", "3번 실패 → failed·저장 없음"을 확인한다(`tests/test_agent_graph.py`).
6. **자기 송금 처리.** 자기 자신에게 보낸 거래의 상대는 이웃이 아니므로 `acct:자기계좌` 사실을 만들지 않는다(거래 `tx`는 남는다).
   실측에서 같은 id가 `account`·`sanctions` 두 줄로 나와 고쳤다.

## 이유
- 되돌아가기를 LLM에 맡기지 않고 `check`(코드)가 정한다. 인용 규칙은 코드 상수이지 프롬프트 부탁이 아니다.
- `interrupt`는 "멈췄다 이어가기"를 상태 저장소에 맡겨 CLI·웹 콘솔이 같은 그래프를 쓸 수 있다. 직접 while 루프로 짜면 콘솔에서
  다시 짜야 한다.
- 3번 상한: 9B 모델이 인용을 빠뜨리는 비율이 PoC에서 2건 중 0건이었고, 무한 재시도는 비용·시간이 안 잡힌다.

## 탈락 후보와 그쪽이 나았을 조건
- **LLM 도구 호출(에이전트가 어떤 도구를 부를지 고르기)**: 경보마다 다른 조사 경로가 필요하면 낫다. 지금은 세 도구를 항상 다 부르는
  편이 재현 가능하고 빠르다(0.7초). `run_cypher_readonly`는 조사관 추가 질문용으로만 둔다.
- **인용 검사 실패 시 바로 사람에게 넘기기**: 모델이 자주 실패하면 재시도가 시간 낭비다. 지금은 자동 재시도 3번이 더 싸다.
- **SQLite 체크포인터 지금 도입**: CLI 한 번 실행 안에서 멈췄다 이어가므로 메모리로 충분. 콘솔이 붙을 때 바꾼다.

## 결과·확인 방법
- `make verify` 통과(테스트 95개). 맥: `make llm-serve` 뒤 `make agent-draft A=<계좌> D=<날짜>` → 초안 본문이 보이고 승인 여부를 묻는다.
  답하면 `str:D-xxxxxxxx status=approved|rejected`. 실측 숫자(초안 시간, 재시도 횟수)는 `docs/runs/`에 적는다.
