# infra/

`docker-compose.yml` 하나에 프로필 5개. 켤 때 `make up P=<프로필>`.

| 프로필 | 서비스 | 단계 |
|---|---|---|
| stream | kafka, flink-jobmanager, flink-taskmanager, lakekeeper(+postgres), seaweedfs | PoC P1 |
| query | trino | PoC P1 |
| graph | neo4j | 2주차 |
| llm | llama-server | PoC P2 |
| console | next.js, langgraph | 2주차 |

PoC P1에서 첫 버전을 만든다.
