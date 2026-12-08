# STS 토큰 수명 12시간 적용 점검 (클라우드)

2026-12-08 · 배경: 맥에서 Flink 잡이 제출 1시간 뒤 `S3Exception 403 access key ID does not exist`로 재시작 반복(`2026-12-08-replayer-cloud.md` 맥 절).

## 원인 정리
- Lakekeeper가 Flink·Trino에 주는 S3 임시 자격증명 수명 = 창고 설정 `sts-token-validity-seconds`(기본 3600). SeaweedFS `iam.json`의 `tokenDuration`은 무관(2m로 바꿔도 발급 토큰은 3600초, JWT `exp`로 확인).
- Flink 작업자 로그에 `S3FileIO - Failed to refresh storage credentials: IllegalArgumentException: Invalid credentials endpoint: null`. Iceberg의 자동 갱신 기능이 있지만 Flink에 넘어간 테이블 속성에 갱신 주소가 빠져 실패한다.
- SeaweedFS 재시작은 영향 없음(재시작 뒤에도 쓰기 성공).
- 설명 못 한 것: 15분 토큰 실험에서 만료 2분 뒤 쓰기가 성공했다(Kafka +2 = Iceberg +2). SeaweedFS가 만료를 언제 강제하는지 미확정. "1시간 이상 켠 잡이 깨진다"는 맥에서 확정.

## 결정: 토큰 수명을 SeaweedFS 최대 12시간(43200)으로
`infra/lakekeeper/storage.json`에 `sts-token-validity-seconds: 43200`. `init.sh`는 창고가 이미 있어도 저장소 설정을 매번 다시 적용한다.

| 확인 | 결과 |
|---|---|
| 기존 창고(3600)에서 `make up P=stream` | init 로그 `done storage (…, sts-token-validity-seconds=43200)`, 관리 API 43200 |
| `make nuke` 뒤 새로 생성 | `done bootstrap / warehouse / storage`, 43200, delete-profile hard 유지 |
| 발급 토큰 수명 | credentials 엔드포인트 `expires-at` − 지금 = 12.0h |
| 끝까지 | 잡 제출 → smoke 3건 → `tx-count` kafka 3 = iceberg 3 |
| `make verify` | OK |

## 남은 것
Flink가 갱신 주소를 받게 하는 근본 해결(B안)은 보류. 12시간 넘게 켜 둔 잡은 `bin/flink cancel` 뒤 재제출(infra/README "알아둘 것").
