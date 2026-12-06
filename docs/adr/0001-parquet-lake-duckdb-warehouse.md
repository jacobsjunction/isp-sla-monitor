# 0001 — Date-partitioned Parquet lake + DuckDB warehouse with natural-key upserts

**Status:** Accepted

## Context

Speed tests are an append-mostly time series: a few to a few hundred rows a day
per line, queried almost always by time range. The pipeline runs on a Raspberry
Pi, so there is no room for a database server, and the existing history lives in
a sqlite file that must stay read-only. Rows can arrive late (a collector that
buffered offline), twice (a re-run import), or corrected (a backend that revises
its numbers).

## Decision

* **Storage of record** is a Parquet "lake":
  `lake/measurements/measured_date=YYYY-MM-DD/part-0.parquet`, zstd-compressed,
  one file per **UTC** day. UTC keeps partitions stable across DST changes and
  across a change of the configured display timezone.
* Every row carries a **deterministic natural key**,
  `sha256(source | measured_at_utc)[:20]`. Re-importing the same source row
  always yields the same key.
* Loads are **upserts per partition**: de-duplicate the batch (latest
  `ingested_at` wins), read only the partitions the batch touches, insert new
  keys, replace keys whose values changed, leave identical rows alone. Changed
  partitions are written to a temp file and `os.replace`-d, so readers never see
  a half-written file. A partition with nothing new is not rewritten at all,
  which makes re-running a load a true no-op (verified by mtime in the tests).
* Every load appends a line to `_loads.jsonl` (rows in/inserted/updated/unchanged).
* The **warehouse** is a DuckDB file per dataset that dbt builds from the lake
  (`read_parquet(..., hive_partitioning=true)`). It is disposable: delete it and
  `dbt build` recreates it.

## Consequences

* Late data costs one partition rewrite, not a table rewrite; a year at 10-minute
  cadence is 365 small files (~7 MB) and rebuilds in seconds.
* One-file-per-day is the right granularity up to roughly 10^5 rows/day; beyond
  that, multiple part files per day (and a compaction step) would be needed.
* Single-writer assumption: two concurrent loads into the same day could race.
  Acceptable for a single collector; a lock file would be the next step.
