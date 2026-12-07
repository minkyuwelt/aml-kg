#!/bin/sh
# Lakekeeper 첫 설정: 부트스트랩(약관 동의) + 창고 "warehouse" 등록. 이미 돼 있으면 건너뛴다 (멱등).
set -eu
LK=http://lakekeeper:8181/management/v1
H='Content-Type: application/json'

if curl -fs "$LK/info" | grep -q '"bootstrapped":true'; then
  echo "skip  bootstrap"
else
  curl -fsS -X POST "$LK/bootstrap" -H "$H" -d '{"accept-terms-of-use": true}' >/dev/null
  echo "done  bootstrap"
fi

if curl -fs "$LK/warehouse" | grep -q '"name":"warehouse"'; then
  echo "skip  warehouse"
else
  curl -fsS -X POST "$LK/warehouse" -H "$H" --data @/init/warehouse.json
  echo
  echo "done  warehouse"
fi
