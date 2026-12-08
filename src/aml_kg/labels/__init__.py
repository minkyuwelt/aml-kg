"""세탁 라벨·Patterns 사건 적재기. 결과는 Iceberg `eval` 네임스페이스에만 들어간다(ADR 0006).

학습·평가 코드만 import한다. 스트림(replay)·조사관 화면·에이전트 쪽은 import 금지.
"""
