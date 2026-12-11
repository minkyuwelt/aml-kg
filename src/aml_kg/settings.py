"""환경에 따라 정해지는 설정값. 환경변수 또는 프로젝트 루트 `.env`에서 읽는다(.env.example 참고).
매번 바뀌는 값(--limit 등)은 여기가 아니라 각 CLI의 옵션이다.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    kafka_bootstrap: str = "localhost:9094"  # 맥에서 직접 실행 기준. 컨테이너 안이면 kafka:9092
    tx_topic: str = "tx.raw"
    lakekeeper_uri: str = "http://localhost:8181/catalog"  # 컨테이너 안이면 lakekeeper:8181
    warehouse: str = "warehouse"
    trino_host: str = "localhost"  # 컨테이너 안이면 trino
    trino_port: int = 8080
    llm_base_url: str = "http://localhost:8090/v1"  # llama-server(맥, Docker 밖). 로컬 고정
    neo4j_uri: str = "bolt://localhost:7688"  # 맥 포트 7688. 컨테이너 안이면 neo4j:7687
    neo4j_user: str = "neo4j"
    neo4j_password: str = "aml-local-only"  # compose NEO4J_AUTH와 같은 값. 로컬 전용, 비밀 아님


settings = Settings()
