# PoC P1 2단계: Flink가 Kafka tx.raw를 읽는다 (print 싱크)
2026-12-07 · 클라우드 컨테이너(x86_64, dockerd 직접 기동) · 브랜치 `claude/poc-p1-flink`

## 명령
1. `make up P=stream`
2. `make flink-job J=01_print_tx`
3. `make flink-jobs`
4. `make kafka-smoke`
5. `docker logs aml-flink-taskmanager | grep '+I\['`
6. `curl localhost:8081/overview`, `make mem`

## 출력 (핵심만)
```
aml-flink-init         skip flink-sql-connector-kafka-5.0.0-2.1.jar / skip iceberg-flink-runtime-2.1-1.11.0.jar
aml-kafka              Up (healthy)
aml-flink-jobmanager   Up (healthy)   0.0.0.0:8081->8081/tcp
aml-flink-taskmanager  Up (healthy)
Job ID: fed6c3153a026c1c73d964e02e173c8f  … insert-into_default_catalog.default_database.tx_print (RUNNING)
sent   tx_id=b4588dff partition=2 offset=0
recv   tx_id=b4588dff partition=2 offset=0   took 0.5s
+I[b4588dff, 2026-12-03T14:02, A, B, 9800.0, USD]
overview: taskmanagers 1, slots-total 4, jobs-running 1, flink-version 2.1.0
```

| 컨테이너 | 메모리 (유휴, 잡 1개) | 한도 |
|---|---|---|
| aml-flink-taskmanager | 436 MiB | 2 GiB |
| aml-flink-jobmanager | 357 MiB | 1.25 GiB |
| aml-kafka | 336 MiB | 1 GiB |

## 판정
통과 기준: Kafka에 넣은 거래 1건이 TaskManager 로그에 같은 tx_id로 찍힌다 → **통과**

## 메모
- 첫 기동에서 `download_jars.sh`가 curl 실패를 삼키고 성공으로 끝나 JobManager가 `cp` 단계에서 죽었다. `set -euo pipefail` + `&&` 체인 제거로 고침. 클라우드는 프록시 CA 때문에 컨테이너 안 curl이 막히므로 CA를 넘겨 다운로드 경로를 따로 시험했고, 맥에서는 그대로 된다.
- Kafka 메시지의 `ts`("2026-12-03T14:02:00")는 `json.timestamp-format.standard = ISO-8601`로 TIMESTAMP(3) 파싱됨.
- 잡은 체크포인트가 없어 재시작하면 사라진다. Iceberg 단계에서 체크포인트를 켠다.
- 맥 실측(기동 시간, 메모리)은 민규가 돌려서 별도 파일로.
