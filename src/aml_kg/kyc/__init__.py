"""accounts CSV 적재와 합성 KYC(architecture 2절).
이름·생년·국적·대표자는 전부 Faker가 만든 가짜다(safety.md).

aml.accounts        원본 그대로. account_id = Bank ID + ":" + 계좌 번호 (거래 쪽은 앞 0을 뗌)
aml.kyc_customers   고객 4종 주체마다 이름·생년·국적 (시드 = entity_id, 재실행 동일).
                    make plant가 이 중 300명의 이름을 제재 변형으로 덮어쓴다(sanctions/)
aml.kyc_persons     법인 하나당 대표자 1명
aml.kyc_system_entities  country·direct 주체. 고객 표에 들어가지 않는다(ADR 0008)
"""
