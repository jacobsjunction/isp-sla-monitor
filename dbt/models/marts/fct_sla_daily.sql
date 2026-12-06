-- Daily SLA verdict against the plan. A day "breaches" when fewer than
-- target_pass_rate of its tests reached compliance_fraction x advertised.
-- Days with very few tests are flagged low_confidence rather than hidden.
select
    d.measured_date_local,
    d.n_tests,
    d.download_pass_rate,
    d.upload_pass_rate,
    d.both_pass_rate,
    d.download_p50 / p.advertised_down_mbps as download_p50_ratio,
    d.download_pass_rate < p.target_pass_rate as download_breach,
    d.upload_pass_rate < p.target_pass_rate as upload_breach,
    d.n_tests < 6 as low_confidence
from {{ ref('fct_speed_daily') }} d
cross join {{ ref('dim_plan') }} p
