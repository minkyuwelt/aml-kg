# Flink 03 잡: acct.features 시간 창 특징 (클라우드)
2026-12-10 · 클라우드 컨테이너 · 브랜치 `claude/flink-features`

## 명령

```
make up P=stream
make flink-job J=03_features
make features-smoke        # 세 번
make flink-restart-tm → make features-smoke
make features-count
```

## 출력 (핵심만)

`make features-smoke` (기준 시각은 tx.raw 마지막 거래 + 2일 0시로 매번 뒤로 간다. 맥에서 이 방식의 한계가 드러나 수정, `2026-12-10-flink-features-mac.md`):

```
sent   거래 7건, 기준 시각 2022-09-20T00:00:00
account    window_end                기대                          실제
8000TESTA  …T00:00:00  (1, 9500.0, 1, 1.0)     (1, 9500.0, 1, 1.0)
8000TESTA  …T01:00:00  (2, 19300.0, 2, 1.0)    (2, 19300.0, 2, 1.0)
8000TESTC  …T02:00:00  (0, 0.0, 0, 0.0)        (0, 0.0, 0, 0.0)
8000TESTC  …T02:30:00  (1, 9900.0, 1, 0.4975)  (1, 9900.0, 1, 0.4975)
8000TESTA  +1일 T01:00  (2, 10300.0, 1, 1.0)   (2, 10300.0, 1, 1.0)
OK
```

세 번 연속 OK(기준 09-20, 09-23, 09-26). `make flink-restart-tm` 뒤 잡이 RUNNING으로 돌아오고 네 번째 smoke도 OK.

기존 tx.raw 20,021건(합성, 시간순 아님)에 대해 acct.features 19,970줄. 거래당 달러 쪽 수(보낸·받은 각 50%)와 비슷. 늦은 거래 폐기가 거의 없는 것은 밀린 메시지를 한 번에 읽어 워터마크가 거의 안 움직인 덕이라 실시간 재생에서는 다를 수 있다.

메모리: taskmanager 710 MiB / 2 GiB, jobmanager 765 MiB / 1.25 GiB (03 잡 하나).

## 판정
통과 기준: smoke 5줄 전부 기대값과 같고, 두 번 돌려도 같고, TaskManager 재시작 뒤에도 같다 → **통과**.

## 메모
- Flink는 SELECT 하나에 OVER 창 하나만 허용해 2시간 창을 안쪽, 24시간 창을 바깥 SELECT에 뒀다.
- 워터마크는 파티션 4개 중 가장 느린 것을 따른다. 데이터가 한 파티션에만 오면 창이 안 닫혀 처음 smoke는 5줄 중 2줄만 나왔다. `scan.watermark.idle-timeout`은 모든 파티션이 같은 순간 멎는 경우 도움이 안 됐다(빼고 기록만). smoke는 마감 거래를 파티션마다 보낸다.
- smoke 기준 시각을 "마지막 거래 + 1일"로 하고 0시로 **내림**했더니 이전 회차의 +25시간 거래가 24시간 창에 섞여 cnt가 1 많았다. 다음다음 날 0시로 올림해 해결.
- 잡을 다시 제출할 때 옛 잡 cancel이 안 된 채 둘이 돈 적이 있다. `make flink-jobs`에 RUNNING이 하나인지 볼 것(infra/README에 적음).
