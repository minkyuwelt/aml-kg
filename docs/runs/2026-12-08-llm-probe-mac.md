# PoC P2: llama-server + Qwen3.5-9B 도구 호출 맥 실측
2026-12-08 · 맥 M6 32GB(Metal, Docker 밖) · 브랜치 `claude/llm-probe` · llama.cpp b12977

## 명령
```
brew install llama.cpp
make llm-serve            # llama-server -hf bartowski/Qwen_Qwen3.5-9B-GGUF:Q4_K_M --jinja --port 8090 -c 16384
curl … /v1/chat/completions   (생각 켬/끔 비교, 아래)
make llm-probe
```

## 출력 (핵심만)
모델 파일 6.16GB(Q4_K_M) + mmproj(비전, 안 씀). 기동 로그: `blk.32.nextn … ignoring`(MTP 층 미사용, 계획대로), `n_slots = 4`.

생각(reasoning) 켠 상태의 첫 요청: 200토큰을 전부 `reasoning_content`에 쓰고 `content` 비어 있음, 8.0초.
`chat_template_kwargs: {enable_thinking: false}`로 끄면 26토큰·1.0초에 한국어 한 문장. 속도 **25 tok/s**(prompt 32~50 tok/s).

`make llm-probe` (요청마다 생각 끔, max_tokens 300):

| 묶음 | 결과 | 초 | 메모 |
|---|---|---|---|
| ① 도구 호출 ×5 | 5/5 OK | 3.4, 2.2, 2.2, 2.2, 2.2 | 매번 53토큰, 이름·인자(account, date) 정확 |
| ② 도구 불필요 ×2 | 2/2 OK (tool_calls 없음) | 2.5, 0.9 | 레이어링 설명은 맞음. **STR을 "Short-Term Rate"로 답함** |
| ③ 인용 초안 ×2 | 2/2 OK | 5.3, 5.1 | 3문장 모두 [id] 있음, 모르는 id 없음. 127·129토큰 |

## 판정
통과 기준: 도구 호출 5/5, 각 10초 이내 → **통과** (최장 3.4초). ②③은 참고 측정이며 전부 통과.

## 메모
- Qwen3.5는 기본이 "생각 켬"이다. 끄지 않으면 도구 호출 한 번에 수십 초가 되므로 에이전트 코드는 요청마다 끄고, 필요한 단계(STR 초안)에서만 켠다.
- 모델이 AML 용어를 모른다(STR → 단기 금리). 조사 에이전트 프롬프트에는 용어와 근거를 **전부 넣어 주어야** 하고, 모델의 배경지식에 기대지 않는다. 인용 초안이 통과한 것도 근거를 전부 줬기 때문이다.
- 첫 요청(3.4초)만 느린 것은 프롬프트 캐시가 비어서다. 이후는 도구 정의 부분이 캐시에 맞아 2.2초.
- 도구 호출 응답은 매번 53토큰으로 같았다. 형식이 안정적이라는 뜻. Ollama 대체 조건(형식 불안정)은 발동하지 않았다.
- 포트 8090(8080 Trino, 8081 Flink). 모델 캐시는 `~/.cache/huggingface/hub/`(저장소 밖).
