"""Dagster definitions.

Each dataset (``real`` and ``synthetic``) gets the same asset graph, built by a
factory and namespaced by key prefix and group::

    <dataset>/lake_measurements -> <dataset>/dbt_marts -> <dataset>/sla_analysis
                                                       -> <dataset>/alerts
                                                       -> <dataset>/report_card

``real/live_speedtest`` (one real speed test) is deliberately *not* upstream of
anything and lives in its own job, so materialising the analysis graph never
consumes bandwidth. Both schedules ship STOPPED: turning collection on is an
explicit decision for whoever runs the daemon.

Validate:     dagster definitions validate -m isp_sla.orchestration.definitions
Materialise:  dagster asset materialize -m isp_sla.orchestration.definitions \
                  --select 'group:synthetic'
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import dagster as dg
import pandas as pd

from isp_sla.config import Settings, load_settings
from isp_sla.storage import ParquetLake


class SettingsResource(dg.ConfigurableResource):
    """Wraps :func:`isp_sla.config.load_settings` so runs can override paths."""

    config_path: str | None = None
    data_dir: str | None = None

    def get(self) -> Settings:
        overrides = {"data_dir": Path(self.data_dir)} if self.data_dir else {}
        return load_settings(self.config_path, **overrides)


def _legacy_db_path() -> Path:
    return Path(os.environ.get("ISP_SLA_LEGACY_DB", Path.home() / "speedtest_results.db"))


def build_dataset_assets(dataset: str) -> list:
    prefix = [dataset]
    group = dataset

    @dg.asset(
        key_prefix=prefix,
        group_name=group,
        kinds={"parquet"},
        description=f"Date-partitioned Parquet lake of {dataset} measurements.",
    )
    def lake_measurements(
        context: dg.AssetExecutionContext, settings: SettingsResource
    ) -> dg.MaterializeResult:
        s = settings.get()
        lake = ParquetLake(s.lake_dir(dataset))
        if dataset == "real":
            from isp_sla.collector.sqlite_import import read_legacy

            db = _legacy_db_path()
            if db.exists():
                res = lake.upsert(read_legacy(db, timezone=s.timezone))
                context.log.info(f"legacy import: {res.summary()}")
            else:
                context.log.warning(f"legacy DB {db} not found; using lake as-is")
        else:
            from isp_sla.synthetic import SyntheticSpec, generate

            df, truth = generate(
                SyntheticSpec(
                    advertised_down_mbps=s.plan.download_mbps, advertised_up_mbps=s.plan.upload_mbps
                )
            )
            lake.clear()  # synthetic data is fully reproducible: rebuild, never accrete
            res = lake.upsert(df)
            (s.dataset_dir(dataset) / "ground_truth.json").write_text(
                json.dumps(
                    {"changepoint": truth.changepoint, "outages": truth.outages},
                    default=str,
                    indent=2,
                )
            )
            context.log.info(f"synthetic load: {res.summary()}")
        st = lake.stats()
        return dg.MaterializeResult(metadata={
            "rows": st["rows"], "partitions": st["partitions"], "first": str(st["first"]),
            "last": str(st["last"]), "failed_tests": st["failed"],
        })  # fmt: skip

    @dg.asset_check(asset=lake_measurements, description="measurement_id is unique")
    def lake_unique_ids(settings: SettingsResource) -> dg.AssetCheckResult:
        df = ParquetLake(settings.get().lake_dir(dataset)).read()
        dupes = int(df["measurement_id"].duplicated().sum())
        return dg.AssetCheckResult(passed=dupes == 0, metadata={"duplicates": dupes})

    @dg.asset_check(asset=lake_measurements, description="speeds/latency physically plausible")
    def lake_values_plausible(settings: SettingsResource) -> dg.AssetCheckResult:
        df = ParquetLake(settings.get().lake_dir(dataset)).read()
        bad = int(
            (
                (df[["download_mbps", "upload_mbps", "ping_ms"]] < 0).any(axis=1)
                | (df["download_mbps"] > 100_000)
                | (df["ping_ms"] > 60_000)
            ).sum()
        )
        return dg.AssetCheckResult(passed=bad == 0, metadata={"implausible_rows": bad})

    @dg.asset_check(
        asset=lake_measurements, description="newest test is under 26 hours old", blocking=False
    )
    def lake_freshness(settings: SettingsResource) -> dg.AssetCheckResult:
        df = ParquetLake(settings.get().lake_dir(dataset)).read()
        last = df["measured_at"].max() if len(df) else None
        age_h = (datetime.now(UTC) - last).total_seconds() / 3600 if last is not None else None
        ok = age_h is not None and age_h < 26
        return dg.AssetCheckResult(
            passed=ok, severity=dg.AssetCheckSeverity.WARN,
            metadata={"last_test": str(last), "age_hours": round(age_h or -1, 1)},
        )  # fmt: skip

    @dg.asset(
        key_prefix=prefix,
        group_name=group,
        deps=[lake_measurements],
        kinds={"dbt", "duckdb"},
        description="dbt build (staging -> marts, plus dbt tests) into the DuckDB warehouse.",
    )
    def dbt_marts(
        context: dg.AssetExecutionContext, settings: SettingsResource
    ) -> dg.MaterializeResult:
        from isp_sla.transform import run_dbt

        s = settings.get()
        ok = run_dbt(s, dataset, "build", quiet=True)
        results = json.loads(
            (s.dataset_dir(dataset) / "dbt_target" / "run_results.json").read_text()
        )["results"]
        statuses = pd.Series([r["status"] for r in results]).value_counts().to_dict()
        if not ok:
            raise dg.Failure(f"dbt build failed: {statuses}")
        import duckdb

        con = duckdb.connect(str(s.warehouse_path(dataset)), read_only=True)
        counts = {
            t: con.execute(f"select count(*) from marts.{t}").fetchone()[0]
            for (t,) in con.execute(
                "select table_name from information_schema.tables where table_schema = 'marts'"
            ).fetchall()
        }
        con.close()
        return dg.MaterializeResult(
            metadata={"dbt_statuses": statuses, **{f"rows_{k}": v for k, v in counts.items()}}
        )

    @dg.asset_check(asset=dbt_marts, description="all dbt data tests passed in the last build")
    def dbt_tests_passed(settings: SettingsResource) -> dg.AssetCheckResult:
        path = settings.get().dataset_dir(dataset) / "dbt_target" / "run_results.json"
        tests = [
            r for r in json.loads(path.read_text())["results"] if r["unique_id"].startswith("test.")
        ]
        failed = [r["unique_id"] for r in tests if r["status"] not in ("pass", "skipped")]
        return dg.AssetCheckResult(
            passed=not failed, metadata={"n_tests": len(tests), "failed": failed}
        )

    @dg.asset(
        key_prefix=prefix,
        group_name=group,
        deps=[dbt_marts],
        description="Changepoints, anomalies and SLA confidence intervals (analysis.json).",
    )
    def sla_analysis(settings: SettingsResource) -> dg.MaterializeResult:
        from isp_sla.analysis import run_analysis, write_analysis

        s = settings.get()
        res = run_analysis(s, dataset)
        write_analysis(s, dataset, res)
        dl = res.sla.get("download_pass_rate", {})
        return dg.MaterializeResult(metadata={
            "download_pass_rate": dl.get("estimate"), "ci_low": dl.get("ci_low"),
            "ci_high": dl.get("ci_high"), "verdict": dl.get("verdict"),
            "level_shifts": len(res.level_shifts), "outages": len(res.outages),
            "statement": dg.MetadataValue.md(res.statements.get("download_pass_rate", "")),
        })  # fmt: skip

    @dg.asset_check(asset=sla_analysis, description="every CI contains its point estimate")
    def ci_brackets_estimate(settings: SettingsResource) -> dg.AssetCheckResult:
        from isp_sla.analysis import load_analysis

        sla = load_analysis(settings.get(), dataset)["sla"]
        bad = [
            k
            for k, e in sla.items()
            if not e["ci_low"] - 1e-9 <= e["estimate"] <= e["ci_high"] + 1e-9
        ]
        return dg.AssetCheckResult(passed=not bad, metadata={"violations": bad})

    @dg.asset(
        key_prefix=prefix,
        group_name=group,
        deps=[sla_analysis],
        description="New alerts (de-duplicated) to stdout, JSONL and optional webhook.",
    )
    def alerts(
        context: dg.AssetExecutionContext, settings: SettingsResource
    ) -> dg.MaterializeResult:
        from isp_sla.alerting import (
            AlertEngine,
            JsonlFileSink,
            StdoutSink,
            WebhookSink,
            default_rules,
        )
        from isp_sla.alerting.engine import RuleContext
        from isp_sla.analysis import load_analysis

        s = settings.get()
        sinks = [StdoutSink(), JsonlFileSink(s.alerts_dir(dataset) / "alerts.jsonl")]
        if hook := WebhookSink.from_env(s.alerting.webhook_url_env):
            sinks.append(hook)
        engine = AlertEngine(default_rules(), sinks, s.alerts_dir(dataset) / "state.json")
        new = engine.run(load_analysis(s, dataset), RuleContext(s, dataset, datetime.now(UTC)))
        by_sev = pd.Series([a.severity for a in new], dtype=object).value_counts().to_dict()
        return dg.MaterializeResult(metadata={"new_alerts": len(new), "by_severity": by_sev})

    @dg.asset(
        key_prefix=prefix,
        group_name=group,
        deps=[sla_analysis],
        description="Static HTML report card and PNG charts under docs/.",
    )
    def report_card(settings: SettingsResource) -> dg.MaterializeResult:
        from isp_sla.report.render import build_report

        out = build_report(settings.get(), dataset)
        return dg.MaterializeResult(metadata={"path": dg.MetadataValue.path(str(out))})

    checks = [lake_unique_ids, lake_values_plausible, dbt_tests_passed, ci_brackets_estimate]
    if dataset == "real":  # freshness is meaningless for a generated dataset
        checks.append(lake_freshness)
    return [
        lake_measurements,
        dbt_marts,
        sla_analysis,
        alerts,
        report_card,
        *checks,
    ]


@dg.asset(
    key_prefix=["real"],
    group_name="collection",
    kinds={"speedtest"},
    description="Run ONE real speed test and land it in the real lake (uses bandwidth).",
)
def live_speedtest(
    context: dg.AssetExecutionContext, settings: SettingsResource
) -> dg.MaterializeResult:
    from isp_sla.collector import get_backend, run_collection

    s = settings.get()
    m, res = run_collection(get_backend("speedtest-cli"), ParquetLake(s.lake_dir("real")))
    context.log.info(f"{m.status}: down={m.download_mbps} up={m.upload_mbps} ping={m.ping_ms}")
    return dg.MaterializeResult(metadata={
        "status": m.status, "download_mbps": m.download_mbps, "upload_mbps": m.upload_mbps,
        "ping_ms": m.ping_ms, "inserted": res.rows_inserted,
    })  # fmt: skip


real_assets = build_dataset_assets("real")
synthetic_assets = build_dataset_assets("synthetic")

collect_job = dg.define_asset_job(
    "collect_speedtest", selection=dg.AssetSelection.assets(live_speedtest)
)
refresh_real_job = dg.define_asset_job("refresh_real", selection=dg.AssetSelection.groups("real"))

collect_schedule = dg.ScheduleDefinition(
    job=collect_job, cron_schedule="7 */3 * * *",  # every 3h, off the hour
    default_status=dg.DefaultScheduleStatus.STOPPED,
    description="Spread tests across the day so the congestion profile is estimable.",
)  # fmt: skip
refresh_schedule = dg.ScheduleDefinition(
    job=refresh_real_job, cron_schedule="23 6 * * *",
    default_status=dg.DefaultScheduleStatus.STOPPED,
)  # fmt: skip

_assets = [a for a in [*real_assets, *synthetic_assets] if isinstance(a, dg.AssetsDefinition)]
_checks = [c for c in [*real_assets, *synthetic_assets] if not isinstance(c, dg.AssetsDefinition)]

defs = dg.Definitions(
    assets=[*_assets, live_speedtest],
    asset_checks=_checks,
    jobs=[collect_job, refresh_real_job],
    schedules=[collect_schedule, refresh_schedule],
    resources={"settings": SettingsResource()},
)

__all__ = ["defs"]
