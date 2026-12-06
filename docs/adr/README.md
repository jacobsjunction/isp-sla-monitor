# Architecture Decision Records

Lightweight ADRs (context, decision, consequences). Status is one of
Proposed / Accepted / Superseded.

| # | Decision | Status |
|---|----------|--------|
| [0001](0001-parquet-lake-duckdb-warehouse.md) | Date-partitioned Parquet lake + DuckDB warehouse with natural-key upserts | Accepted |
| [0002](0002-dbt-for-sql-python-for-statistics.md) | dbt owns SQL-shaped transforms; Python owns statistics | Accepted |
| [0003](0003-sla-definition-and-uncertainty.md) | SLA definition, failures as misses, and three-valued verdicts with intervals | Accepted |
| [0004](0004-outage-semantics.md) | Outages are observed failures, corroborated by ≥ 2 tests | Accepted |
| [0005](0005-from-scratch-changepoint-and-anomaly.md) | From-scratch PELT/CUSUM and robust anomalies, with practical-significance gates | Accepted |
| [0006](0006-real-vs-synthetic-and-privacy.md) | Hard separation of real and synthetic data; privacy at the collector boundary | Accepted |
| [0007](0007-dagster-plain-assets.md) | Dagster plain assets calling dbt in a subprocess, not `@dbt_assets` | Accepted |
