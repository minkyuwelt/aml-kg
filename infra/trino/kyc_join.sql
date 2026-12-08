-- 거래에 나오는 (은행, 계좌) 수와 그중 accounts에 있는 수. 같아야 정상 (make kyc-count).
with k as (
  select from_bank b, from_account n from transactions
  union select to_bank, to_account from transactions
)
select cast(count(*) as varchar) || ' / ' || cast(count(a.account_id) as varchar)
-- 거래 은행 코드는 Bank ID 앞에 0이 1~2개 붙어 있어 숫자로 비교한다.
from k left join accounts a on try_cast(a.bank as bigint) = try_cast(k.b as bigint) and a.number = k.n;
