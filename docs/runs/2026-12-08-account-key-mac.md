# 계좌 번호 유일성 확인 (맥, Trino)
2026-12-08 · 맥 · `aml.transactions` 5,078,345행 · 온톨로지 v1 설계 중 확인

## 명령
```
make trino-sql Q="select count(distinct from_account) a, count(distinct (from_bank, from_account)) ab from transactions"
make trino-sql Q="select from_account, array_agg(distinct from_bank) banks, count(*) n from transactions group by from_account having count(distinct from_bank) > 1"
make trino-sql Q="select count(distinct to_account) a, count(distinct (to_bank, to_account)) ab from transactions"
```

## 출력
| 쪽 | 계좌 번호 수 | (은행, 번호) 쌍 수 |
|---|---|---|
| 보낸 쪽 | 496,995 | 496,999 |
| 받은 쪽 | 420,636 | 420,640 |

두 은행에 나타나는 번호 4개(각 11건): 80FA55EF0 [0138832, 013858] · 80A7FD400 [0027755, 0028248] · 81211BC00 [0142574, 01490] · 8135B8250 [0221731, 027444].

## 판정
계좌 번호만으로는 유일하지 않다 → 그래프 키는 `은행코드:계좌번호`. 온톨로지 `Account.id`와 SHACL 규칙 1·2에 반영.

## 메모
은행 코드 쌍이 앞자리가 비슷해(`0138832`/`013858`) 생성기 잡음으로 보이지만, 데이터는 그대로 두고 키로 흡수한다.
