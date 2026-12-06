select
    date_trunc('month', s.measured_date_local)::date as month,
    count(*) as n_tests,
    count(*) filter (where s.is_down) as n_down,
    quantile_cont(s.download_mbps, 0.05) as download_p5,
    quantile_cont(s.download_mbps, 0.50) as download_p50,
    quantile_cont(s.upload_mbps, 0.50) as upload_p50,
    {{ pass_rate('s.meets_download') }} as download_pass_rate,
    {{ pass_rate('s.meets_upload') }} as upload_pass_rate,
    {{ pass_rate('s.meets_download and s.meets_upload') }} as both_pass_rate,
    any_value(p.target_pass_rate) as target_pass_rate,
    {{ pass_rate('s.meets_download') }} >= any_value(p.target_pass_rate) as download_meets_target
from {{ ref('stg_measurements') }} s
cross join {{ ref('dim_plan') }} p
group by 1
order by 1
