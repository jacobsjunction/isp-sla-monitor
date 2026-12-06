# 0007 — Dagster plain assets calling dbt in a subprocess, not `@dbt_assets`

**Status:** Accepted

## Context

`dagster-dbt`'s `@dbt_assets` maps each dbt model to its own Dagster asset,
which is attractive. Here the same dbt project runs against two datasets, each
with its own warehouse path, lake glob and target directory, supplied through
environment variables. `@dbt_assets` binds one manifest to one asset set, and
the multi-dataset environment plumbing fought the integration.

## Decision

* An asset **factory** builds the same graph per dataset under a key prefix and
  group: `lake_measurements → dbt_marts → sla_analysis → {alerts, report_card}`.
* `dbt_marts` runs `dbt build` (models and tests) through the same subprocess
  helper as the CLI. It surfaces per-status counts and mart row counts as
  metadata, and an asset check fails if any dbt test failed in `run_results.json`.
* Asset checks: key uniqueness, physical plausibility, freshness (real only, WARN
  severity), dbt tests, and "every CI brackets its estimate".
* `real/live_speedtest` is deliberately **not upstream** of anything, so
  materialising the analysis graph never spends bandwidth. It runs in its own
  job on a 3-hourly schedule (spreading tests across the day makes the
  congestion profile estimable). Both schedules ship **STOPPED**.

## Consequences

* Model-level lineage lives in dbt docs rather than the Dagster UI, a deliberate
  trade for one code path shared by the CLI, tests and orchestration.
* Migrating to `@dbt_assets` later is local to `dbt_marts` if per-model
  materialisation control becomes valuable.
