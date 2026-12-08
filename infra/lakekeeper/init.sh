#!/bin/sh
# Lakekeeper 첫 설정: 부트스트랩(약관 동의) + 창고 "warehouse" 등록. 멱등.
# 창고 저장소 설정(storage.json)은 매번 다시 적용해서, 파일을 고치면 기존 창고에도 반영된다.
set -eu
LK=http://lakekeeper:8181/management/v1
H='Content-Type: application/json'
STORAGE=/init/storage.json

if curl -fs "$LK/info" | grep -q '"bootstrapped":true'; then
  echo "skip  bootstrap"
else
  curl -fsS -X POST "$LK/bootstrap" -H "$H" -d '{"accept-terms-of-use": true}' >/dev/null
  echo "done  bootstrap"
fi

WAREHOUSES=$(curl -fs "$LK/warehouse")
if echo "$WAREHOUSES" | grep -q '"name":"warehouse"'; then
  echo "skip  warehouse"
else
  # 창고 이름·프로젝트 + storage.json의 내용(바깥 중괄호만 벗겨서) 합치기
  curl -fsS -X POST "$LK/warehouse" -H "$H" --data "{
    \"warehouse-name\": \"warehouse\",
    \"project-id\": \"00000000-0000-0000-0000-000000000000\",
    \"delete-profile\": { \"type\": \"hard\" },
    $(sed '1d;$d' "$STORAGE")
  }" >/dev/null
  echo "done  warehouse"
  WAREHOUSES=$(curl -fs "$LK/warehouse")
fi

ID=$(echo "$WAREHOUSES" | sed 's/.*"id":"\([^"]*\)".*"name":"warehouse".*/\1/')
curl -fsS -X POST "$LK/warehouse/$ID/storage" -H "$H" --data @"$STORAGE" >/dev/null
echo "done  storage ($ID, sts-token-validity-seconds=$(grep -o '"sts-token-validity-seconds": [0-9]*' "$STORAGE" | grep -o '[0-9]*$'))"
