# PoC P1 3단계: 창고(SeaweedFS) + 안내 데스크(Lakekeeper) 기동
2026-12-07 · 클라우드 컨테이너(x86_64, dockerd 직접 기동) · 브랜치 `claude/poc-p1-lake`

## 명령
1. `make up P=stream`
2. `make lake-smoke` (두 번)
3. `docker compose … run --rm lakekeeper-init` (멱등 확인)
4. `GET /catalog/v1/<prefix>/namespaces/smoke/tables/ping/credentials` (STS 발급 확인)
5. `make lake-ls`, `make mem`

## 출력 (핵심만)
```
aml-lakekeeper-init   done bootstrap / done warehouse   (재실행: skip bootstrap / skip warehouse)
aml-seaweedfs, aml-postgres, aml-lakekeeper   Up (healthy)
warehouse  warehouse → prefix 01a24fcc-…
table      smoke.ping
metadata   s3://warehouse/iceberg/01a24fcc-…/metadata/00000-….gz.metadata.json
seaweedfs  metadata file exists
OK                                   (두 번째 실행도 OK, 테이블 중복 생성 없음)
credentials: s3.access-key-id=ASIA…, s3.session-token=…, s3.endpoint=http://seaweedfs:8333/  ← STS 동작
lake-ls:   iceberg/01a24fcc-…/metadata/00000-….gz.metadata.json
```

| 컨테이너 | 메모리 (유휴) | 한도 |
|---|---|---|
| aml-lakekeeper | 25 MiB | 512 MiB |
| aml-postgres | 70 MiB | 256 MiB |
| aml-seaweedfs | 82 MiB | 512 MiB |
| (Flink TM/JM, Kafka) | 478 / 361 / 358 MiB | 2 GiB / 1.25 GiB / 1 GiB |

stream 프로필 전체 합계 약 1.4 GiB.

## 판정
통과 기준: Lakekeeper가 만든 테이블의 메타데이터 파일이 SeaweedFS 버킷에 실제로 존재 → **통과**

## 메모
- Lakekeeper 이미지는 quay.io에만 있어 클라우드 세션용 환경 `aml-kg`를 만들어 quay.io를 허용했다. 맥에서는 해당 없음.
- SeaweedFS 구성은 Lakekeeper 자체 CI(`.github/workflows/seaweedfs.yml`)와 같은 방식: `mini` 모드 + `-s3.config`/`-s3.iam.config`에 STS 블록. Lakekeeper 문서가 SeaweedFS를 STS 공식 테스트 대상으로 명시.
- Lakekeeper 문서: SeaweedFS·MinIO는 원격 서명이 안전하지 않으므로 `remote-signing-enabled: false`, `sts-enabled: true`.
- SeaweedFS mini는 자체 Iceberg REST 카탈로그(8181)와 Lance(9101)를 내장한다. 혼동을 피하려고 둘 다 껐다(`-s3.port.iceberg=0 -s3.port.lance=0`).
- `/catalog/v1/config` 응답의 prefix는 `overrides`가 아니라 `defaults`에 있다.
- 맥(pyiceberg)에서 직접 테이블을 읽으려면 Lakekeeper가 돌려주는 endpoint가 `seaweedfs:8333`이라 호스트에서 안 풀린다. Flink·Trino는 컨테이너 안이라 문제없음. 맥에서 직접 읽을 일이 생기면 그때 해결(`/etc/hosts` 또는 컨테이너 안 실행).
