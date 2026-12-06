# isp-sla-monitor

**Hold your ISP to its advertised speeds, using time-series data engineering instead of anecdotes.**

`isp-sla-monitor` collects speed tests and lands them in a date-partitioned Parquet lake with
idempotent loads. dbt then models percentiles, SLA compliance, congestion and outage windows in
DuckDB. On top of that it detects changepoints and anomalies with from-scratch PELT and CUSUM,
reports SLA compliance with honest confidence intervals, raises alerts, and renders a static
**ISP report card**. Dagster orchestrates the whole pipeline. It runs on a Raspberry Pi.

[Report card (real data)](docs/report/index.html) · [Synthetic at-scale demo](docs/report/synthetic-demo.html) · [Architecture decisions](docs/adr/README.md)

---

## Real findings

> Source: 115 real speed tests from the owner's line, **2024-09-02 → 2024-12-21** (110 days,
> nearly all at about 12:00), imported read-only from a legacy sqlite log. They are measured against a
> configured plan of 300/300 Mbit/s, where a test passes if it reaches 80% of advertised and the
> target is 90% of tests passing. Edit `config/settings.yaml` if your plan differs.

| | Estimate | 95% CI | Verdict |
|---|---|---|---|
| Download pass rate (≥ 240 Mbit/s) | **77%** | 68–84% | **breach** (whole CI below 90%) |
| Upload pass rate (≥ 240 Mbit/s) | **37%** | 28–46% | **breach** |
| Median download | 303 Mbit/s | 300–303 | n/a |
| 5th-percentile download | 46 Mbit/s | 37–68 | n/a |
| Median upload | 187 Mbit/s | 152–208 | n/a |

1. **When the line works, it delivers full speed, but it fails often and badly.** The median test
   is 303 Mbit/s on a 300 Mbit/s plan. Yet 23% of tests miss the 80% floor, and the worst 5% are
   below about 46 Mbit/s. The failure mode is intermittent collapse (tests at 12–50 Mbit/s), not a
   gentle slowdown: 24 tests were both statistically anomalous and at least 20% below their
   expected level.
2. **The SLA breach is statistically solid even at n = 115.** The download pass rate's upper
   95% bound (84%) is still below the 90% target. The interval is the wider of a Wilson interval
   and a day-block bootstrap.
3. **A distinct bad week: 2024-11-29 → 2024-12-06.** PELT finds the daily median falling from
   303 to 139 Mbit/s (−54%) and then recovering on 2024-12-07. Six of the eight tests in that
   window missed the floor.
4. **Upload is far more variable than download** (p5 ≈ 18, median 187, p95 ≈ 340 Mbit/s). Read this
   with care: the advertised upload is a configured assumption, and the test host's own network
   path is part of every measurement.

**What this data cannot tell you, and the report says so:** there is no time-of-day congestion
profile, because almost every test ran at the same hour. There is no outage rate either, because
the legacy logger stored successful tests only. That gap is why the collector records failures
and the Dagster schedule spreads tests across the day.

![Every real download test with PELT segments](docs/img/real_tests_timeline.png)

<p>
<img src="docs/img/real_ecdf.png" width="49%" alt="ECDF of real download and upload as % of advertised">
<img src="docs/img/real_pass_rate_ci.png" width="49%" alt="Real pass rates with 95% CIs vs target">
</p>

## At scale: synthetic demo (clearly labelled, not real)

`isp_sla.synthetic` generates a year of tests at a 10-minute cadence: **52,560 rows** with evening
congestion that is deeper at weekends, Poisson outages, sporadic anomalies and a planted
degradation (−38% from 2025-08-08). The same pipeline runs on it end to end in about 80 s on the Pi,
with other jobs sharing the CPU. Because the ground truth is known, the detectors can be scored:

| Detector check (synthetic) | Result |
|---|---|
| Planted degradation changepoint | found, **0 days** off |
| Planted outages recovered (windows of ≥ 2 failed tests) | **22 / 22** |
| Outage windows with no planted outage | **0** |
| Isolated single-test failures (reported, not called outages) | 99 |
| Worst weekday hour | 20:00, at 72% of the off-peak median |

![Synthetic daily percentiles with changepoint and outages](docs/img/synthetic_daily_bands.png)

<img src="docs/img/synthetic_congestion.png" width="60%" alt="Synthetic congestion profile by hour">

## Architecture

```mermaid
flowchart LR
    subgraph Collect
        ST[speedtest-cli backend]
        OK[Ookla CLI backend]
        SQ[(legacy sqlite<br/>read-only)]
        SY[synthetic generator]
    end
    subgraph Lake["Parquet lake (per dataset)"]
        P[measured_date=YYYY-MM-DD/<br/>part-0.parquet<br/>natural-key upserts]
    end
    subgraph Warehouse["DuckDB + dbt"]
        STG[stg_measurements]
        M1[fct_speed_hourly / daily<br/>p5 · p50 · p95]
        M2[fct_sla_daily<br/>mart_sla_monthly]
        M3[mart_congestion_profile]
        M4[fct_outage_windows]
    end
    subgraph Analytics
        CP[PELT + CUSUM]
        AN[robust STL-style anomalies]
        CI[Wilson + day-block bootstrap]
    end
    ST & OK & SQ --> P
    SY -. synthetic dataset only .-> P
    P --> STG --> M1 & M2 & M3 & M4
    M1 & P --> CP & AN & CI
    M4 --> AJ[analysis.json]
    CP & AN & CI --> AJ
    AJ --> AL[Alert rules<br/>stdout · JSONL · webhook]
    AJ --> RP[HTML report card<br/>+ PNG charts]
    DG{{Dagster assets,<br/>checks and schedules}} -.orchestrates.-> P & STG & AJ & AL & RP
```

| Layer | What it does | Where |
|---|---|---|
| Collector | Pluggable backends (`speedtest-cli`, Ookla CLI JSON) plus a read-only importer for the legacy sqlite DB. Failures become rows, and identifying fields are dropped at the boundary. | `src/isp_sla/collector/` |
| Storage | UTC date-partitioned Parquet with deterministic natural keys, idempotent upserts, late-arrival and correction handling, atomic partition swaps and a load audit log | `src/isp_sla/storage.py`, [ADR 0001](docs/adr/0001-parquet-lake-duckdb-warehouse.md) |
| Transform | dbt-duckdb staging → marts, plan thresholds injected as vars, schema plus singular tests | `dbt/`, [ADR 0002](docs/adr/0002-dbt-for-sql-python-for-statistics.md) |
| Analytics | PELT (checked against a brute-force optimum), robust CUSUM, seasonal robust z-scores, SLA intervals with three-valued verdicts | `src/isp_sla/analytics/`, [ADR 0003](docs/adr/0003-sla-definition-and-uncertainty.md), [ADR 0005](docs/adr/0005-from-scratch-changepoint-and-anomaly.md) |
| Alerting | Pure-function rules (outage, degradation, CUSUM early warning, SLA breach), fingerprint de-duplication across runs, stdout/JSONL/webhook sinks | `src/isp_sla/alerting/`, [ADR 0004](docs/adr/0004-outage-semantics.md) |
| Orchestration | Dagster asset factory per dataset, 5 asset checks, collection and refresh jobs, schedules shipped STOPPED | `src/isp_sla/orchestration/`, [ADR 0007](docs/adr/0007-dagster-plain-assets.md) |
| Report | Jinja2 HTML report card, matplotlib charts, detector validation on synthetic data | `src/isp_sla/report/` |

## Quickstart

```bash
make install                 # python3 -m venv .venv, pinned deps, editable install, git hooks
make test                    # unit + integration tests (no real data needed)

make synthetic               # 1 year of labelled synthetic tests -> dbt -> analysis -> alerts -> report
make real LEGACY_DB=~/speedtest_results.db   # import your own log (opened read-only)
open docs/report/index.html
```

Individual steps:

```bash
isp-sla import-sqlite ~/speedtest_results.db   # idempotent: re-running inserts 0 rows
isp-sla collect                                # ONE real speed test (uses bandwidth)
isp-sla synth --days 365 --interval 10
isp-sla transform --dataset real               # dbt build (models + tests)
isp-sla analyze  --dataset real                # -> data/real/analysis.json
isp-sla alert    --dataset real [--lookback-days 7] [--resend]
isp-sla report   --dataset real                # -> docs/report/index.html + docs/img/*.png
isp-sla status
```

Orchestration:

```bash
export DAGSTER_HOME=$PWD/.dagster_home
make dagster-validate
make dagster-materialize     # both dataset groups once; never runs the live speed test
dagster dev -m isp_sla.orchestration.definitions   # UI; turn schedules on there if you want them
```

### Configuration

`config/settings.yaml` holds the plan (advertised down/up, compliance fraction, target pass rate),
timezone, outage thresholds, analytics knobs and alerting thresholds. Point `ISP_SLA_CONFIG` at a
private, gitignored `config/settings.local.yaml` for anything personal. To enable the webhook sink,
export `ISP_SLA_WEBHOOK_URL`. It posts `{"text": ..., "alerts": [...]}`, which works with
Slack-style incoming webhooks. No URL or secret is ever read from a committed file.

## Engineering notes

* **Idempotency is tested, not assumed.** Re-loading identical data rewrites zero partitions
  (checked by file mtime). A correction rewrites only its own day. Duplicates within a batch
  resolve to the latest ingestion.
* **Statistical code has reference tests.** PELT is checked against an O(n²) optimal partition on
  20 random series. Wilson coverage is checked by simulation. The block bootstrap is shown to
  widen on day-correlated data.
* **Real data drove the robustness work.** The first run on the real log produced a trivial
  306 → 301 Mbit/s "degradation" and about 40 CUSUM alarms. Practical-significance gates,
  Huber-clipped CUSUM and re-arming fixed both (see the git history and ADR 0005).
* **Privacy by schema.** No column exists for IP, ISP, coordinates or test-server identity.
  Error strings are scrubbed of IPs and URLs. `data/`, `*.db`, `*.duckdb` and `*.parquet` are
  gitignored and blocked by a pre-commit hook.
* **Tooling:** ruff (lint and format), pytest (89 tests, including dbt and Dagster integration
  runs against temporary lakes), pre-commit, GitHub Actions (lint, 3.12/3.13 test matrix, Dagster
  validation, synthetic smoke run), exact pins in `pyproject.toml` plus a full transitive
  `requirements-lock.txt`.

## Repository layout

```
config/settings.yaml          plan + thresholds (generic, non-identifying)
src/isp_sla/
  collector/                  speedtest-cli, Ookla CLI, legacy sqlite importer
  storage.py  schema.py       Parquet lake + canonical schema
  synthetic.py                labelled generator with ground truth
  transform.py                dbt runner
  analytics/                  changepoint.py, anomaly.py, sla.py
  analysis.py  validation.py  per-dataset analysis + detector scoring
  alerting/                   rules engine + sinks
  orchestration/              Dagster definitions
  report/                     charts + HTML template
dbt/                          staging, marts, macros, tests
docs/adr/                     architecture decision records
docs/report/  docs/img/       generated report card + charts
tests/                        unit + integration tests
```

## Limitations

* The real history samples one hour of the day, so it cannot speak to evening congestion yet.
* A speed test measures the whole path, including the test host and home network. A wired test
  host gives fairer evidence against an ISP.
* The change-in-mean cost does not detect variance-only changes, such as a line that becomes
  erratic while its median stays put.
* The lake assumes a single writer.

## License

MIT. See [LICENSE](LICENSE).
