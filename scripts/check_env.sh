#!/usr/bin/env bash
# 로컬 준비물 점검. 실패해도 멈추지 않고 전부 보여 준다.
ok()   { printf "  \033[32m✔\033[0m %s\n" "$1"; }
miss() { printf "  \033[31m✘\033[0m %s\n" "$1"; }

echo "aml-kg 로컬 환경 점검"

command -v docker >/dev/null && ok "docker $(docker --version | cut -d' ' -f3 | tr -d ,)" || miss "docker 없음 (Docker Desktop + WSL 연동)"
docker compose version >/dev/null 2>&1 && ok "docker compose $(docker compose version --short)" || miss "docker compose 없음"
command -v uv >/dev/null && ok "uv $(uv --version | cut -d' ' -f2)" || miss "uv 없음: curl -LsSf https://astral.sh/uv/install.sh | sh"
command -v python3 >/dev/null && ok "python $(python3 --version | cut -d' ' -f2)" || miss "python3 없음"
command -v node >/dev/null && ok "node $(node --version)" || miss "node 없음 (2주차 콘솔부터 필요)"
command -v nvidia-smi >/dev/null && ok "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)" || miss "nvidia-smi 없음 (llm 프로필에 필요)"

echo
echo "메모리 (WSL2에 할당된 양)"
free -h | awk 'NR<=2'
echo
echo "디스크 (현재 폴더)"
df -h . | awk 'NR<=2'
