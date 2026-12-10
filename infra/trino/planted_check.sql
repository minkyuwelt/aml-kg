-- 심은 고객 수 / 그중 kyc_customers 이름이 실제로 심은 이름인 수. 같아야 정상 (make sanctions-count).
select cast(count(*) as varchar) || ' / ' || cast(count_if(c.name = p.planted_name) as varchar)
from eval.planted_matches p join kyc_customers c on c.entity_id = p.customer_id;
