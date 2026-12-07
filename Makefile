# 자주 치는 명령을 짧게. 민규가 VS Code 터미널(WSL2)에서 친다.
# 프로필: stream / query / graph / llm / console  (docs/tech-stack.md 2절)

COMPOSE := docker compose -f infra/docker-compose.yml

.PHONY: help check up down ps logs mem

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-16s %s\n", $$1, $$2}'

check: ## 로컬 준비물 확인 (docker, uv, python, nvidia)
	@bash scripts/check_env.sh

up: ## 프로필 켜기. 예: make up P=stream
	$(COMPOSE) --profile $(P) up -d

down: ## 전부 끄기 (볼륨은 유지)
	$(COMPOSE) --profile stream --profile query --profile graph --profile llm --profile console down

ps: ## 켜진 서비스
	$(COMPOSE) ps

logs: ## 로그 따라가기. 예: make logs S=flink-jobmanager
	$(COMPOSE) logs -f $(S)

mem: ## 컨테이너별 메모리 (PoC P3 실측용)
	docker stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}"
