# PoC P3: 메모리 실측 (맥)
2026-12-08 · 맥 M6 32GB · stream+query 프로필 + llama-server 동시 기동, 재생 끝난 유휴 상태 · 브랜치 `claude/llm-probe`

## 명령
```
make mem                                   # docker stats 한 번
ps -o rss= -p $(pgrep -x llama-server)     # llama-server 상주 메모리
```

## 출력 (핵심만)

| 컨테이너 | 사용 / 한도 |
|---|---|
| aml-trino | 3.20 / 4 GiB |
| aml-flink-taskmanager | 1.41 / 2 GiB |
| aml-flink-jobmanager | 0.98 / 1.25 GiB |
| aml-kafka | 0.49 / 1 GiB |
| aml-seaweedfs | 0.29 / 0.5 GiB |
| aml-postgres | 0.09 / 0.25 GiB |
| aml-lakekeeper | 0.05 / 0.5 GiB |

| 묶음 | 사용 | 한도 합 |
|---|---|---|
| `stream` (6개) | 3.3 GiB | 5.5 GiB |
| `query` (Trino) | 3.2 GiB | 4 GiB |
| Docker VM 전체 | — | 15.63 GiB |
| llama-server (Docker 밖) | RSS 3.3 GB | 모델 6.2GB는 Metal 버퍼라 RSS에 다 안 잡힘. 실제 7GB 안팎 |

같은 Docker에 다른 프로젝트 컨테이너(dartkg-neo4j 2.4GiB, db-neo4j 0.9GiB, db-pg)가 떠 있어 3.3GiB를 쓰고 있었다.

## 판정
통과 기준: 프로필별 RAM 확정, `stream` 10GB 이하 → **통과**. `stream` 한도 합 5.5GiB, 사용 3.3GiB. RisingWave 전환 조건 미발동.

## 메모
- Trino는 유휴에도 3.2GiB로 보인다. JVM이 힙(한도의 80%)을 기동 때 전부 잡기 때문(`InitialRAMPercentage=80`). 실제 부하와 무관한 숫자.
- Flink TM 1.4GiB는 재생 뒤 유휴 수치. 508만 건 재생 중 수치는 `docs/runs/2026-12-08-stream-mac.md`.
- 예산표(tech-stack 2절) 추정 `stream` 6~8GB → 실측 한도 5.5GiB. `graph` 프로필(Neo4j)은 아직 없어 추정 그대로.
- 다른 프로젝트 컨테이너는 쓰지 않을 때 내려 두면 3.3GiB가 비는다(`docker stop dartkg-neo4j db-neo4j db-pg`). 사용자 선택.
