-- Every staged measurement is counted exactly once in the daily fact.
select 1
from (select count(*) as n from {{ ref('stg_measurements') }}) s
cross join (select sum(n_tests) as n from {{ ref('fct_speed_daily') }}) d
where s.n != d.n
