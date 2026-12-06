-- p5 <= p50 <= p95 must hold for every daily and hourly bucket.
select 'daily' as grain, measured_date_local::varchar as bucket
from {{ ref('fct_speed_daily') }}
where download_p5 > download_p50 or download_p50 > download_p95
   or upload_p5 > upload_p50 or upload_p50 > upload_p95
union all
select 'hourly', measured_hour_local::varchar
from {{ ref('fct_speed_hourly') }}
where download_p5 > download_p50 or download_p50 > download_p95
