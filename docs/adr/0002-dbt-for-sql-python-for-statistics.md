# 0002 — dbt owns SQL-shaped transforms; Python owns statistics

**Status:** Accepted

## Context

Most of the work is relational (rollups, percentiles, gaps-and-islands, joins to
the plan) but some is not (PELT, bootstrap confidence intervals, robust
decomposition). Doing everything in pandas hides the lineage; doing everything in
SQL produces unreadable statistics.

## Decision

* **dbt-duckdb** builds `staging.stg_measurements` (typed, de-duplicated,
  timezone-localised, SLA flags) and the marts: `fct_speed_hourly`,
  `fct_speed_daily`, `fct_sla_daily`, `mart_sla_monthly`,
  `mart_congestion_profile`, `fct_outage_windows`, `dim_plan`.
* The plan (advertised speeds, compliance fraction, target pass rate), outage
  thresholds and timezone come from `config/settings.yaml` and are passed as
  `--vars`, so the SQL holds no magic numbers.
* dbt tests cover keys, accepted values, ranges, and three singular invariants:
  p5 ≤ p50 ≤ p95, outage windows are disjoint, and daily counts reconcile with
  staging.
* Python (`isp_sla.analytics`) reads the marts for daily series and the lake for
  test-level data, and owns everything statistical.
* dbt is invoked **in a subprocess**. In-process `dbtRunner` left a cached DuckDB
  connection open, after which any read-only connection to the same file in the
  same process failed. The subprocess also isolates dbt's global state from
  Dagster and pytest.

## Consequences

* The SLA logic is inspectable as SQL and testable with dbt tests; statistical
  code is unit-tested against known answers (including an unpruned brute-force
  reference for PELT).
* Percentiles use `quantile_cont` (interpolated), which matters for buckets with
  few tests.
