# OpenSanctions 명단과 Pairs 정답지

제재 매칭(architecture 2절·5.2)의 명단과 정답지. 둘 다 **CC BY-NC 4.0**(비상업). 포트폴리오·학습 용도는 문제없고, 상업 전환 시 OpenSanctions 라이선스가 필요하다(`docs/tech-stack.md` C5).

## 1. 명단: `sanctions` 데이터셋

- 출처: https://data.opensanctions.org/datasets/latest/sanctions/ (`latest`는 날짜 붙은 아티팩트로 307 리다이렉트 → `curl -L`). 우리가 받은 판: **`20261209194705-dvx`**(2026-12-09 19:47, `make sanctions`의 `SNAPSHOT`).
- 크기: 엔티티 311,889건, `entities.ftm.json` 391MB(`docs/runs/2026-12-10-opensanctions-mac.md`).
- 형식: FollowTheMoney(FtM). 한 줄에 엔티티 하나, `schema`(Person·Company·Organization·Vessel·Address…), `properties`는 **값이 전부 리스트**(이름 여러 개, 생년 후보 여러 개). 여러 정부 명단의 같은 사람을 하나로 묶은 것이라 그렇다.
- 우리가 남기는 것: `target: true`이고 schema가 Person·Company·Organization인 것만. 선박·주소 같은 부속 엔티티는 뺀다.
- 맥 적재 결과: target 엔티티 61,802(Person 41,373 / Organization 17,839 / Company 2,590), 이름 287,625, 17.5초(`docs/runs/2026-12-10-opensanctions-mac.md`).
- 두 표로 편다: `aml.sanctions`(엔티티 1행, 첫 생년·첫 국적) + `aml.sanction_names`(이름 1개 1행, kind = name/alias/weakAlias, caption 포함). **매칭은 이름 표에** 하고 결과는 엔티티로 모은다. 어느 이름 하나라도 닮으면 그 엔티티가 후보다.

## 2. 정답지 1: OpenSanctions Pairs

- 출처: HF `sanctions-er-anon/opensanctions_pairs`(승인제, 조건 동의 시 자동 승인), 논문 arXiv 2603.11051(NeurIPS 2026 데이터셋 트랙). 원본은 https://www.opensanctions.org/docs/opensource/pairs/ 의 2025-12-09 스냅샷 v1.
- 내용: 755,540쌍. `left`/`right`가 명단과 같은 FtM 엔티티, `judgement`가 positive(같은 실체, 76.9%) / negative(23.1%). 전문가(OpenSanctions 분석가) 판정.
- 이용 조건 3개(동의함): 비상업 연구·평가만, **외부 데이터와 결합해 재식별하지 않음**, 새 판이 나오면 옛 판 삭제. 우리는 쌍을 그대로 매칭기 채점에만 쓰고, 고객 표와 조인하지 않는다(심기는 Pairs가 아니라 명단 이름을 쓴다).
- 적재: `eval.sanction_pairs`(pair_id, judgement, 양쪽 id·schema·caption·이름 목록·생년·국적). 평가 코드만 읽는다.
- 참고 숫자(논문): 규칙 매처 F1 91.3% vs GPT-4o 98.9% vs 로컬 14B 98.2%. 우리 4열 비교표(`docs/tech-stack.md` 결정 매칭)를 이 옆에 놓는다.

## 3. 정답지 2: 심은 변형 (`make plant`)

합성 고객(`aml.kyc_customers`) 중 entity_id의 sha1 순서로 300명을 고르고, 이름을 제재 이름의 변형으로 바꾼다. 개인·개인사업자에는 Person 이름, 법인·조합에는 Company·Organization 이름. 라틴 문자 이름만 후보.

| 변형 | 예 | 적용 조건 |
|---|---|---|
| typo | `Norouzi` → `Norouzl` | 항상 |
| swap | `Kevin Berger` → `Berger Kevin` | 두 단어 이상 |
| squash | `Tate-Walker` → `TateWalker` | 공백·점·하이픈·아포스트로피가 있을 때 |

정답(`customer_id`, `sanction_id`, 원 이름, 심은 이름, 변형)은 `eval.planted_matches`. 시드 고정이라 두 번 돌려도 같다. 실행 순서는 `make kyc` → `make sanctions` → `make plant`(plant가 kyc_customers를 덮어쓴다). 점검은 `make sanctions-count`(마지막 줄 300 / 300).

## 4. 설계에 미치는 영향

| 결정 | 내용 |
|---|---|
| 매칭 단위 | 이름 1개(sanction_names 행). 엔티티는 결과를 모으는 단위 |
| 정답지 역할 | Pairs = 매칭기 자체 점수(공정), 심은 변형 = 파이프라인 끝까지 연결 시험(쉬움) |
| 온톨로지 | `aml:SanctionedEntity` ↔ FtM(exactMatch, ADR 0008). `os_id` = FtM `id` |
