---
paths:
  - "infra/**"
  - "Makefile"
---
# 인프라 규칙

- `infra/docker-compose.yml` 하나, 프로필 `stream` / `query` / `graph` / `console`. `llm`은 Docker 밖(맥 네이티브 llama-server).
- 서비스마다 `mem_limit`, `container_name: aml-<이름>`, `profiles:` 필수. 이미지 태그는 고정(`latest` 금지).
- 버전 고정표(바꾸면 ADR): Kafka 4.3.0 · Flink 2.1.0-scala_2.12-java17 · Iceberg flink runtime·aws bundle 1.11.0 · Hadoop client 3.4.1 · SeaweedFS 4.56 · Lakekeeper v0.15.1 · Trino 484 · Neo4j 5.x · Postgres 17.
- 포트 표는 `infra/README.md`에 유지. 호스트 포트는 겹치지 않게 한곳에서 관리.
- 초기화(토픽 생성, 스키마 생성)는 `*-init` 서비스로 분리하고 멱등하게(`--if-not-exists`).
- 모든 서비스에 `healthcheck`. `depends_on`은 `condition: service_healthy`.
- 바꾼 뒤에는 반드시 `docker compose -f infra/docker-compose.yml --profile <p> config`로 문법 확인, 가능하면 실제로 띄워 점검 스크립트까지.
- 볼륨은 named volume. `make down`은 볼륨을 지우지 않는다. 지우는 타깃은 `make nuke`로 분리하고 확인 문구를 넣는다.
