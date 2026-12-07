# 0004. 주제 확정, 기술 스택 v2.1 (맥 반영, 열린 항목 해소)
2026-12-07 · 채택

## 상황
ADR 0001은 주제를 "작업 가설"로 두었다. 장비가 맥으로 바뀌었고(ADR 0003), 기술 선정에 "확인 필요"가 남아 있었다. 맥북이 없는 날에 조사만으로 닫을 수 있는 것을 닫았다.

## 결정 1. 주제 확정
**AML 경보 분류(🟢/🟡/🔴) + 조사 보조 에이전트(근거 꾸러미 → STR 초안 → 사람 승인).** 대안 B(점수 모델만)·C(제재 매칭 서비스)·D(스트림 모니터링 플랫폼)와 비교표는 `docs/problem-definition.md` 7절. 바꿀 수 있는 창은 1주차 끝(12/14) 하나만 남긴다.

## 결정 2. 기술 스택 v2.1 (v2에서 바뀐 것)
| 항목 | v2 | v2.1 | 이유 |
|---|---|---|---|
| Flink·Iceberg 버전 | Flink 2.x | Flink 2.1.0 (Scala 2.12, Java 17) + `iceberg-flink-runtime-2.1` 1.11.x | Iceberg 다중 엔진 표가 Flink 2.1을 1.11.0부터 지원. 공식 예시 조합 |
| LLM 서빙 위치 | Docker `llm` 프로필 | Docker 밖, llama-server Metal | 맥 Docker는 GPU 미지원 |
| vLLM 비교군 | vLLM (CUDA) | vllm-metal (vLLM 공식 Apple Silicon 플러그인) | 맥에서 돌릴 수 있는 유일한 vLLM 경로 |
| OpenSanctions Pairs | 라이선스 확인 필요 | CC BY-NC 4.0 확인, 1차 정답지로 확정 | HF 데이터 카드·논문 본문 |
| GATv2 참고 수치 | 1차 확인 필요 | 확인 완료 (AUPRC 64.85%, XGBoost 38.46%) | arXiv 2609.37155 초록·표 |
| GNN 실행 | CUDA | PyTorch MPS, 폴백 CPU. 1만 건 표본으로 먼저 측정 | 리스크 표에 추가 |
| Docker 이미지 | 미확인 | 전부 arm64 확인 | `docker manifest inspect` |

## 남은 확인(실행이 필요한 것)
PoC P1~P4 그대로. 특히 P4(CopilotKit에서 LangGraph interrupt 수신)는 문서로 못 닫는다.
