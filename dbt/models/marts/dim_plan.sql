-- The contracted plan the line is measured against (from config/settings.yaml).
select
    {{ var('advertised_down_mbps') }}::double as advertised_down_mbps,
    {{ var('advertised_up_mbps') }}::double as advertised_up_mbps,
    {{ var('compliance_fraction') }}::double as compliance_fraction,
    {{ var('advertised_down_mbps') }} * {{ var('compliance_fraction') }}::double as download_threshold_mbps,
    {{ var('advertised_up_mbps') }} * {{ var('compliance_fraction') }}::double as upload_threshold_mbps,
    {{ var('target_pass_rate') }}::double as target_pass_rate
