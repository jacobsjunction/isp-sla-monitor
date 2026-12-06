select
    measured_date_local,
    count(*) as n_tests,
    count(*) filter (where is_completed) as n_completed,
    count(*) filter (where is_down) as n_down,
    {{ percentile_cols('download_mbps', 'download') }},
    avg(download_mbps) as download_mean,
    {{ percentile_cols('upload_mbps', 'upload') }},
    quantile_cont(ping_ms, 0.50) as ping_p50,
    quantile_cont(ping_ms, 0.95) as ping_p95,
    {{ pass_rate('meets_download') }} as download_pass_rate,
    {{ pass_rate('meets_upload') }} as upload_pass_rate,
    {{ pass_rate('meets_download and meets_upload') }} as both_pass_rate
from {{ ref('stg_measurements') }}
group by all
order by measured_date_local
