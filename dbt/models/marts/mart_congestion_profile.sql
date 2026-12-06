-- Time-of-day congestion profile: how each local hour compares with the
-- line's own best (off-peak, 02:00-05:59) median.
with by_hour as (
    select
        hour_of_day,
        case when is_weekend then 'weekend' else 'weekday' end as day_type,
        count(*) as n_tests,
        {{ percentile_cols('download_mbps', 'download') }},
        quantile_cont(ping_ms, 0.50) as ping_p50,
        {{ pass_rate('meets_download') }} as download_pass_rate
    from {{ ref('stg_measurements') }}
    group by all
),

baseline as (
    select quantile_cont(download_mbps, 0.5) as offpeak_p50
    from {{ ref('stg_measurements') }}
    where hour_of_day between 2 and 5 and is_completed
)

select
    h.*,
    b.offpeak_p50,
    h.download_p50 / nullif(b.offpeak_p50, 0) as download_vs_offpeak
from by_hour h
cross join baseline b
order by day_type, hour_of_day
