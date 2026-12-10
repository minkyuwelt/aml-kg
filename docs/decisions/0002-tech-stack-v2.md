# 0002. 기술 스택 v2 (2026 논문 반영)
2026-12-07 · 채택

## 상황
v1 초안을 2026년 논문·릴리스로 다시 검증했다.

## 결정
`docs/tech-stack.md` 2절 표. 요약:
Kafka 4.3 · Flink SQL · Iceberg + Lakekeeper + SeaweedFS · Trino · FIBO/OWL/SHACL · Neo4j + GDS · XGBoost → 귀납형 GNN · Splink → LLM 캐스케이드 · LangGraph(근거 꾸러미·인용 계약·반사실 점검) · 템플릿 기본 + Text2Cypher 실험 · MCP · llama-server + Qwen3.5-9B · MLflow 3 · Next.js + shadcn + NVL + AG-UI 콘솔.

## v1에서 바뀐 것과 이유
| 항목 | v1 | v2 | 이유 |
|---|---|---|---|
| LLM 서빙 | vLLM | llama-server | 8GB GPU에서 vLLM이 비실용적이라는 2026 평가. vLLM은 4주차 비교군 |
| 제재 매칭 | Splink | Splink → LLM 캐스케이드 | OpenSanctions Pairs(LLM 우세) + 연준(캐스케이드가 정확·2배 빠름) |
| 매칭 정답지 | 심은 변형만 | OpenSanctions Pairs 1차 + 변형 2차 | 심은 변형만으로는 실제보다 쉽게 나온다 |
| 에이전트 내부 | 단계만 정의 | 근거 꾸러미·인용 출력 계약·자동 검사·반사실 점검 | arXiv 2604.19755 |
| GNN | Multi-GNN 참고 | 귀납형 우선(GraphSAGE+), 해석 가능 특징 비교군 추가 | 새 계좌가 계속 들어옴(F4) |
| UI | Streamlit | Next.js 콘솔 (1주차 Streamlit 점검 화면도 두지 않음) | 사용자 요청: 실무 도구 수준. interrupt → 승인 버튼 연결 |

## 결과·확인 방법
PoC P1~P4 통과 기준은 `docs/tech-stack.md` 6절. 실패 시 백업은 5절.
