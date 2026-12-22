# 0019. 제재 이름 매칭: Splink(Fellegi-Sunter) + rapidfuzz 비교군
2026-12-22 · 채택 · 참고 ADR 0014(3항 대체), `docs/tech-stack.md` 결정 6

## 상황
에이전트의 `check_sanctions`는 정규화 뒤 **완전 일치**만 본다(ADR 0014 3항). 심은 변형 300명(`eval.planted_matches`,
typo 113·squash 95·swap 92)은 글자 하나가 다르거나 공백이 없거나 단어 순서가 바뀐 이름이라 완전 일치로는 **0명** 잡힌다.
F7(철자·순서·별칭 매칭, 이유 붙임)이 비어 있다. 설계 전 "왜" 검사: ① 쓰는 쪽은 `check_sanctions`와 비교표 ② 없으면 심은
300명이 0명 ③ 더 단순한 rapidfuzz는 이름 점수 하나뿐이라 생년·국적을 결합하지 못하고 "왜 같은 사람인가"를 항목별로 말하지
못한다. 그래서 rapidfuzz는 **비교군**으로 같은 표에 둔다.

## 결정
1. **모델**: Splink 5(DuckDB) Fellegi-Sunter. 고객 16.6만 명 × 제재 이름 28.8만 건(별칭 포함, 엔티티당 4.7개)을
   `link_only`로 잇는다. 코드는 `src/aml_kg/match/`(prep·model·fuzzy·evaluate·cli).
2. **정규화**(prep.py): `name_norm` = 대문자 + 구분 문자(공백·하이픈·점·쉼표·아포스트로피) 제거 → squash가 완전 일치.
   `name_sorted` = 단어 정렬 뒤 붙임 → swap이 완전 일치. `first3`·`last3` = 첫·끝 단어 앞 3글자(블로킹 키).
   `birth_year` = 생년월일 앞 4자, `nationality` = 대문자 ISO2.
3. **비교 셋**: 이름 5수준(완전 일치 / 단어 순서만 다름 / Jaro-Winkler ≥ 0.95 / ≥ 0.9 / 다름), 생년 완전 일치, 국적 완전
   일치. 각 수준에 한국어 이름(`LEVEL_TEXT`)을 붙여 가중치와 함께 설명 문자열로 만든다("이름 완전 일치 +16.0, 생년 다름 -1.2 …").
4. **블로킹**(예측): `first3` 같음 OR `last3` 같음 OR `name_sorted` 같음. 전수 비교 480억 쌍을 피한다.
5. **학습**: 사전 확률은 `estimate_probability_two_random_records_match([name_norm 일치, name_sorted 일치], recall=0.7)`,
   u는 무작위 100만 쌍(시드 0), m은 EM 1회 블록 `first3=first3 OR first3=last3 OR last3=first3`(swap 쌍도 학습에 들어오게).
   가중치는 `data/match/model.json`에 저장하고 채점은 다시 학습하지 않는다.
6. **문턱(결과 보기 전에 고정)**: 매치 = 확률 ≥ **0.5**(`MATCH_PROB`). 경계 구간 0.3~0.8(`BORDER`)은 **수만 센다**(LLM 캐스케이드
   후보 수를 보기 위함, 이번에 LLM 단계는 만들지 않는다). rapidfuzz 비교군 문턱 = `max(ratio(norm), token_sort_ratio)` ≥ **90**.
   상수는 `aml_kg/match/__init__.py`에 있어 에이전트가 splink 없이 읽는다.
7. **정답지 둘, 표본 고정**: ① `eval.planted_matches` 300명 재현율(변형별) ② OpenSanctions Pairs에서 Person·Company·Organization,
   라틴 문자 caption만 골라 **pair_id 정렬 뒤 시드 0으로 10,000쌍** 표본(엔티티당 이름 상한 5). Pairs는 생년·국적을 그대로
   쓰므로 F-S가 유리하고, 심은 300은 **이름만 바꿨고 생년·국적은 원래 합성값**이라 불일치가 가중치를 깎는다. 두 정답지를 다 적는
   이유다. 보조로 정답지 밖 지표: 심지 않은 고객 중 매치율(Splink 전수, rapidfuzz 표본 500명).
8. **출력**: `aml.name_matches(customer_id, sanction_id, customer_name, sanction_name, probability, match_weight, explanation)`,
   확률 ≥ 0.3 행만, 고객·엔티티 쌍당 최고 확률 1행. `check_sanctions`는 완전 일치가 없을 때 이 표의 ≥ 0.5 행을
   `sanction:엔티티` 사실로 넣는다(확률과 항목별 설명 포함, 판단 문장 없음).
9. **긴 작업 규칙 적용**: `make match-check`(행 수·정규화 예) → `make match-sample`(고객 1만 명, 전체 예상 분) → `make match`.
   `--resume`은 없다. 단일 DuckDB 질의라 중간 저장점이 없고, 표본으로 시간을 먼저 재는 것으로 갈음한다. 걸러내는 조건(스키마
   3종·라틴 문자)은 Pairs 표본에만 걸고 심은 300명·고객 표에는 걸지 않는다.

## 이유
- F7·N1: 가중치 합이 그대로 "왜"다. 모델 가중치 한 줄이 조사관 문장이 된다.
- 세 변형은 정규화로 두 가지(squash·swap)가 완전 일치가 되고 typo만 Jaro-Winkler에 기댄다. 비교 수준을 변형에서 거꾸로 설계했다.
- 사전 확률을 숫자로 박지 않고 추정하는 이유: 1e-8처럼 작게 잡으면 완전 일치(+16)도 0.5를 못 넘긴다는 것을 장난감에서 봤다.
- Pairs 표본 10,000쌍·시드 0·이름 상한 5는 맥에서 1분 안에 끝나는 크기. 전수 75만 쌍은 비교군 rapidfuzz가 25분 넘게 걸린다.

## 탈락 후보와 그쪽이 나았을 조건
- **rapidfuzz 단독**: 이름 하나만 비교하면 된다면(생년·국적이 없다면) 이것으로 충분하고 설정도 없다. 비교군으로 남긴다.
- **yente(OpenSanctions 공식 매처)**: 운영 환경이라면 이것. Elasticsearch 한 대가 더 필요하고 우리 KYC 표와 바로 맞물리지 않는다.
- **로컬 LLM 단독**: 쌍마다 추론해야 해서 480억 쌍은커녕 블로킹 뒤 수백만 쌍도 못 돈다. 설명은 되나 재현 불가.
- **캐스케이드 즉시 구현**: 경계 구간이 몇 쌍인지 모른 채 LLM 단계를 만들면 "왜" 검사 ①이 비어 있다. 실측 뒤 수를 보고 결정.
- **블로킹에 생년 포함**: 심은 변형이 생년을 그대로 두지 않아 재현율이 0이 된다. 이름 키만 쓴다.

## 결과·확인 방법
- `make match-check` → 표 세 줄 + 정규화 예 3줄, `OK`. `make match-sample` → 끝 검증 표에 "전체 예상(분)".
  `make match` → `aml.name_matches` 행 수, 매치 고객 수, 경계 구간 수, `data/match/model.json`.
- `make match-eval` → 표 세 개: 심은 300명 변형별 재현율(Splink ≥0.5 / ≥0.3 / rapidfuzz ≥90), 심지 않은 고객 매치율,
  Pairs 표본 정밀도·재현율·F1·초. 숫자는 `docs/runs/2026-12-22-match-mac.md`에.
- 통과 기준(미리): 심은 300명 재현율 Splink ≥0.3 기준 **0.9 이상**, Pairs 표본 Splink F1이 rapidfuzz 이상. 미달이면
  비교 수준(Jaro-Winkler 문턱)만 손보고 다시 재고 ADR에 덧붙인다. 문턱 0.5는 바꾸지 않는다.
- 단위 테스트 `tests/test_match.py`(정규화·비교군·채점 함수·장난감 end-to-end 400×300), `tests/test_agent_tools.py`(확률 매치 사실).
