# 0004 — Outages are observed failures, corroborated by ≥ 2 tests

**Status:** Accepted

## Context

An outage could be inferred from *missing* data, but a collector that is itself
offline (power cut, crashed Pi, Wi-Fi drop) also produces no rows. The legacy
sqlite log stored successful tests only, so it contains no outage evidence at
all.

## Decision

* Collectors **record failures as rows** (`status = 'failed'`, null speeds,
  sanitised error) instead of raising.
* `stg_measurements.is_down` = failed **or** download below `outage_mbps`
  (default 1 Mbit/s, so a test that "completes" at near zero also counts).
* `fct_outage_windows` uses gaps-and-islands: consecutive down tests merge into
  one window while they are at most `outage_max_gap_minutes` apart. A window ends
  at the first subsequent successful test; if there is none it is flagged
  `ongoing`.
* Alerting and reporting require **≥ 2 consecutive down tests**
  (`alerting.outage_min_tests`). A single failed test is weak evidence (the test
  server or the collector may have hiccupped). Isolated failures are counted and
  shown separately, never discarded.
* Gaps with *no* rows are deliberately not called outages.

## Consequences

* On the synthetic year, all 22 planted outages are recovered with 0 false
  positive windows, while 99 isolated failures are reported separately.
* Outage duration resolution equals the test interval. The 3-hourly schedule in
  Dagster trades bandwidth for resolution; tighten it if outages matter more than
  data volume.
* The real dataset cannot support any outage claim. The report says so.
