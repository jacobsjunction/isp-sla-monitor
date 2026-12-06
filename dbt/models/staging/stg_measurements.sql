-- One row per measurement, de-duplicated defensively (the lake already
-- guarantees uniqueness per partition; this also covers cross-partition
-- duplicates if a row's timestamp is ever corrected across midnight).
with source as (
    select * from {{ source('lake', 'measurements') }}
),

deduped as (
    select *
    from source
    qualify row_number() over (partition by measurement_id order by ingested_at desc) = 1
),

localised as (
    select
        *,
        measured_at at time zone '{{ var("timezone") }}' as measured_at_local
    from deduped
)

select
    measurement_id,
    source,
    status,
    measured_at,
    measured_at_local,
    cast(measured_at_local as date) as measured_date_local,
    date_trunc('hour', measured_at_local) as measured_hour_local,
    extract(hour from measured_at_local)::integer as hour_of_day,
    isodow(measured_at_local) as iso_day_of_week,
    isodow(measured_at_local) >= 6 as is_weekend,
    download_mbps,
    upload_mbps,
    ping_ms,
    jitter_ms,
    packet_loss_pct,
    status = 'ok' as is_completed,
    -- "down": the test could not run, or ran but moved (almost) no data
    status = 'failed' or coalesce(download_mbps, 0) < {{ var('outage_mbps') }} as is_down,
    coalesce(download_mbps >= {{ var('advertised_down_mbps') }} * {{ var('compliance_fraction') }}, false)
        as meets_download,
    coalesce(upload_mbps >= {{ var('advertised_up_mbps') }} * {{ var('compliance_fraction') }}, false)
        as meets_upload,
    download_mbps / {{ var('advertised_down_mbps') }} as download_ratio,
    upload_mbps / {{ var('advertised_up_mbps') }} as upload_ratio,
    ingested_at
from localised
