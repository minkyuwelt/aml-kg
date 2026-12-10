"""OpenSanctions 제재 명단과 Pairs 정답지 적재, 심은 변형(architecture 2절).

aml.sanctions          명단 엔티티 1건 1행(Person·Company·Organization, target만). 공개 명단
aml.sanction_names     엔티티의 이름 1개 1행(name/alias/weakAlias). 매칭은 이 표에 한다
eval.sanction_pairs    OpenSanctions Pairs: 전문가가 같다/다르다를 매긴 쌍. 매칭 1차 정답지
eval.planted_matches   합성 고객 이름에 심은 제재 이름 변형의 정답. 2차 정답지

둘 다 CC BY-NC 4.0(비상업). 정답지 두 표는 eval 패키지만 읽는다(safety.md).
실행 순서: make kyc → make sanctions → make plant (plant가 kyc_customers를 덮어쓴다).
"""
