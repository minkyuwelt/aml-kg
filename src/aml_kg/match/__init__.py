"""제재 이름 매칭(ADR 0019). Splink(Fellegi-Sunter) 본 매처 + rapidfuzz 비교군.

prep.py      고객·제재 이름을 같은 모양으로(정규화, 블로킹 키, 생년, 국적)
model.py     Splink 설정·학습·예측 → aml.name_matches
fuzzy.py     rapidfuzz 비교군(이름 점수 하나)
evaluate.py  두 정답지(eval.sanction_pairs 표본, eval.planted_matches)로 정밀도·재현율·시간 표
cli.py       aml-match run(--check/--sample/--learned) · learn · eval

라벨(eval.*)은 evaluate.py만 읽는다. learn은 평가 표본과 안 겹치는 학습 표본의 양성 쌍만 쓴다
(ADR 0020).
문턱 상수는 여기 둔다. agent/tools.py가 splink 없이도 읽어야 해서다(결과 보기 전에 고정).
매칭 자체는 aml.kyc_customers·sanctions·sanction_names만 본다.
"""

MATCH_PROB = 0.5  # Splink: 이 확률 이상이면 매치
BORDER = (0.3, 0.8)  # Splink 경계 구간(LLM 캐스케이드 후보). 수만 센다
FUZZ_MIN = 90  # rapidfuzz 비교군: 이름 점수(0~100) 문턱
