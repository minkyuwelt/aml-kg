# 0003. 개발 장비를 WSL2 노트북에서 MacBook Pro(M6, 32GB)로 변경
2026-12-07 · 채택

## 상황
WSL2 노트북에서 VS Code 연결이 Docker Desktop 내부 배포판에 붙는 문제가 반복됐다. 사용자가 MacBook Pro M6(통합 메모리 32GB)로 로컬 환경을 잡기로 했다.

## 결정
- 로컬 실행 장비는 맥. 터미널은 VS Code 안의 zsh.
- Docker Desktop(또는 OrbStack)으로 Kafka·Flink·Iceberg·Trino·Neo4j·콘솔을 띄운다. Docker 메모리 할당은 16GB 안팎.
- **llama-server는 Docker 밖에서 직접 실행한다.** 맥의 Docker는 Metal GPU를 쓸 수 없다. `brew install llama.cpp`로 설치하고 `make llm`은 호스트 프로세스를 띄운다.
- GNN(PyG)은 PyTorch MPS 백엔드. 지원 안 되는 연산은 CPU 폴백. 학습 시간이 늘면 1만 건 표본으로 먼저 측정하고 모델 크기를 줄인다.

## 영향
| 항목 | 이전(WSL2 + RTX 4070 8GB) | 지금(맥 M6 32GB) |
|---|---|---|
| LLM 모델 크기 상한 | VRAM 8GB → 9B Q4가 한계 | 통합 메모리 → 9B는 여유, 필요하면 14B Q4도 가능 |
| LLM 실행 위치 | Docker `llm` 프로필 | Docker 밖, Metal |
| GNN 학습 | CUDA | MPS (느릴 수 있음) |
| vLLM 비교군(4주차) | CUDA에서 가능 | 맥 네이티브 지원 약함. **비교군 유지 여부 4주차에 재판단** |
| 메모리 경쟁 | WSL 할당량과 윈도우 | Docker VM과 맥 호스트가 32GB 공유 |

## 되돌리는 조건
GNN 학습이 MPS에서 지나치게 느리면 그 단계만 클라우드 GPU나 다른 PC에서 돌린다. 나머지 구조는 바꾸지 않는다.
