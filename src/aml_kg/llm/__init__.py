"""로컬 LLM(llama-server, OpenAI 호환) 접속과 점검. 주소는 settings.llm_base_url 하나로 고정한다.

안전 규칙: 세탁 정답(eval 라벨)은 여기서 import하지 않는다. 에이전트 입력에 들어가면 안 된다.
"""
