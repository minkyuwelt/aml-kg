#!/usr/bin/env bash
# 로컬 준비물 점검. 실패해도 멈추지 않고 전부 보여 준다. macOS와 Linux(WSL2) 둘 다 지원.
ok()   { printf "  \033[32m✔\033[0m %s\n" "$1"; }
miss() { printf "  \033[31m✘\033[0m %s\n" "$1"; }

OS="$(uname -s)"
echo "aml-kg 로컬 환경 점검 ($OS)"

command -v docker >/dev/null && ok "docker $(docker --version | cut -d' ' -f3 | tr -d ,)" || miss "docker 없음 (Docker Desktop 또는 OrbStack)"
docker compose version >/dev/null 2>&1 && ok "docker compose $(docker compose version --short)" || miss "docker compose 없음"
command -v uv >/dev/null && ok "uv $(uv --version | cut -d' ' -f2)" || miss "uv 없음: curl -LsSf https://astral.sh/uv/install.sh | sh"
command -v python3 >/dev/null && ok "python $(python3 --version | cut -d' ' -f2)" || miss "python3 없음"
command -v node >/dev/null && ok "node $(node --version)" || miss "node 없음 (2주차 콘솔부터 필요)"

if [ "$OS" = "Darwin" ]; then
  CHIP="$(sysctl -n machdep.cpu.brand_string)"
  case "$CHIP" in
    Apple*) ok "GPU: $CHIP (Metal 가속, 통합 메모리)" ;;
    *)      miss "Intel 맥: llama.cpp가 CPU로만 돌아감 (llm 프로필 느림)" ;;
  esac
else
  command -v nvidia-smi >/dev/null && ok "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)" || miss "nvidia-smi 없음 (llm 프로필에 필요)"
fi

echo
if [ "$OS" = "Darwin" ]; then
  echo "메모리 (전체)"
  echo "  $(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 )) GB"
  echo
  echo "Docker에 할당된 메모리"
  docker info --format '  {{.MemTotal}}' 2>/dev/null | awk '{printf "  %.1f GB\n", $1/1024/1024/1024}' || echo "  (docker 실행 중이 아님)"
else
  echo "메모리 (WSL2에 할당된 양)"
  free -h | awk 'NR<=2'
fi
echo
echo "디스크 (현재 폴더)"
df -h . | awk 'NR<=2'
