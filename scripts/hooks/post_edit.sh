#!/usr/bin/env bash
# Claude Code PostToolUse 훅: 파이썬 파일을 고치면 ruff 포맷·검사를 바로 돌린다.
# stdin으로 들어오는 JSON에서 file_path만 꺼낸다. 실패해도 작업을 막지 않는다(exit 0).
f=$(python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("tool_input",{}).get("file_path",""))' 2>/dev/null)
case "$f" in
  *.py)
    uv run --quiet ruff format "$f" >/dev/null 2>&1
    uv run --quiet ruff check --fix "$f" 2>&1 | tail -5
    ;;
  infra/docker-compose.yml)
    docker compose -f infra/docker-compose.yml --profile stream --profile query --profile graph --profile console config -q 2>&1 | tail -3
    ;;
esac
exit 0
