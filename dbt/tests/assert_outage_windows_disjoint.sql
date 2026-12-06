-- Outage windows must not overlap and must end at or after they start.
with w as (
    select *, lead(started_at) over (order by started_at) as next_start
    from {{ ref('fct_outage_windows') }}
)
select * from w
where ended_at < started_at or (next_start is not null and ended_at > next_start)
