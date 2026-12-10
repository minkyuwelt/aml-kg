"""평가(ADR 0007·0009): 시간 분할, 경보 예산, 패턴별 사건 적중률, STR 3중 지표.

eval 라벨(eval.tx_labels, eval.patterns)과 매칭 정답지(eval.sanction_pairs, eval.planted_matches)는
이 패키지만 읽는다.
replay·graph 적재기·llm·에이전트·화면은 여기를 import하지 않는다(safety.md).
"""
