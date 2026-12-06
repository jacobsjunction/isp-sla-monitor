-- Outage windows via gaps-and-islands over the ordered test stream.
-- Consecutive "down" tests (failed, or below outage_mbps) form one window as
-- long as they are no more than outage_max_gap_minutes apart. A window ends at
-- the first subsequent successful test (or is flagged ongoing).
--
-- Caveat (documented in ADR 0004): a collector that is itself offline produces
-- *no* rows, which is indistinguishable here from "no tests scheduled"; only
-- tests that ran and failed count as outage evidence.
with ordered as (
    select
        measured_at,
        is_down,
        lag(is_down) over (order by measured_at) as prev_down,
        lag(measured_at) over (order by measured_at) as prev_at,
        first_value(case when not is_down then measured_at end ignore nulls) over (
            order by measured_at rows between 1 following and unbounded following
        ) as next_up_at
    from {{ ref('stg_measurements') }}
),

flagged as (
    select
        *,
        case
            when is_down and (
                prev_down is null or not prev_down
                or measured_at - prev_at > interval ({{ var('outage_max_gap_minutes') }}) minute
            ) then 1 else 0
        end as starts_window
    from ordered
),

islands as (
    select
        *,
        sum(starts_window) over (order by measured_at rows unbounded preceding) as window_seq
    from flagged
),

windows as (
    select
        window_seq,
        min(measured_at) as first_down_at,
        max(measured_at) as last_down_at,
        arg_max(next_up_at, measured_at) as next_up_at,
        count(*) as n_down_tests
    from islands
    where is_down
    group by window_seq
)

select
    window_seq as outage_id,
    first_down_at as started_at,
    coalesce(next_up_at, last_down_at) as ended_at,
    n_down_tests,
    next_up_at is null as ongoing,
    date_diff('second', first_down_at, coalesce(next_up_at, last_down_at)) / 60.0
        as duration_minutes
from windows
order by started_at
