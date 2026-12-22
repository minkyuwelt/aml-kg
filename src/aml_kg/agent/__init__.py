"""조사 에이전트(architecture 9단계): 근거 꾸러미, 조사 도구, LangGraph 순서도.

도구는 사실(Fact)에 id를 붙여 돌려주고, LLM은 그 꾸러미만 읽고 문장마다 [id]를 인용한다.
세탁 정답 라벨(eval.*)은 여기서 읽지 않는다(safety.md).
"""
