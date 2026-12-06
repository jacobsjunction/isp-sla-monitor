"""Command-line entry point: ``isp-sla <command>``."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from isp_sla.config import DATASETS, Settings, load_settings
from isp_sla.storage import ParquetLake

DEFAULT_LEGACY_DB = Path.home() / "speedtest_results.db"


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_import_sqlite(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.collector.sqlite_import import read_legacy

    df = read_legacy(a.path, timezone=s.timezone)
    res = ParquetLake(s.lake_dir("real")).upsert(df)
    _print(
        {"source_rows_valid": len(df), "dropped": df.attrs.get("dropped_rows", 0), **res.summary()}
    )
    return 0


def cmd_collect(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.collector import get_backend, run_collection

    m, res = run_collection(get_backend(a.backend), ParquetLake(s.lake_dir("real")))
    _print({"measurement": {k: v for k, v in vars(m).items()}, "load": res.summary()})
    return 0 if m.status == "ok" else 2


def cmd_synth(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.synthetic import SyntheticSpec, generate

    spec = SyntheticSpec(
        start=datetime.fromisoformat(a.start).replace(tzinfo=UTC),
        days=a.days,
        interval_minutes=a.interval,
        advertised_down_mbps=s.plan.download_mbps,
        advertised_up_mbps=s.plan.upload_mbps,
        seed=a.seed,
    )
    df, truth = generate(spec)
    lake = ParquetLake(s.lake_dir("synthetic"))
    lake.clear()  # reproducible from the spec, so rebuild rather than accrete stale rows
    res = lake.upsert(df)
    truth_path = s.dataset_dir("synthetic") / "ground_truth.json"
    truth_path.write_text(
        json.dumps(
            {"changepoint": truth.changepoint, "outages": truth.outages, "spec": vars(spec)},
            default=str,
            indent=2,
        )
    )
    _print(
        {
            "rows": len(df),
            "inserted": res.rows_inserted,
            "partitions": len(res.partitions_written),
            "ground_truth": str(truth_path),
        }
    )
    return 0


def cmd_transform(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.transform import run_dbt

    return 0 if run_dbt(s, a.dataset, a.dbt_command) else 1


def cmd_analyze(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.analysis import run_analysis, write_analysis

    res = run_analysis(s, a.dataset)
    path = write_analysis(s, a.dataset, res)
    _print(
        {
            "written": str(path),
            "statements": res.statements,
            "level_shifts": res.level_shifts,
            "outages": len(res.outages),
            "anomalies": len(res.anomalies),
            "caveats": res.caveats,
        }
    )
    return 0


def cmd_alert(s: Settings, a: argparse.Namespace) -> int:
    from datetime import timedelta

    from isp_sla.alerting import AlertEngine, JsonlFileSink, StdoutSink, WebhookSink, default_rules
    from isp_sla.alerting.engine import RuleContext
    from isp_sla.analysis import load_analysis

    sinks = [StdoutSink(), JsonlFileSink(s.alerts_dir(a.dataset) / "alerts.jsonl")]
    if hook := WebhookSink.from_env(s.alerting.webhook_url_env):
        sinks.append(hook)
    engine = AlertEngine(default_rules(), sinks, s.alerts_dir(a.dataset) / "state.json")
    ctx = RuleContext(
        s, a.dataset, datetime.now(UTC),
        lookback=timedelta(days=a.lookback_days) if a.lookback_days else None,
    )  # fmt: skip
    new = engine.run(load_analysis(s, a.dataset), ctx, resend=a.resend)
    print(f"{len(new)} new alert(s); webhook {'enabled' if len(sinks) == 3 else 'not configured'}")
    return 0


def cmd_report(s: Settings, a: argparse.Namespace) -> int:
    from isp_sla.report.render import build_report

    print(build_report(s, a.dataset))
    return 0


def cmd_status(s: Settings, a: argparse.Namespace) -> int:
    _print({d: ParquetLake(s.lake_dir(d)).stats() for d in DATASETS})
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="isp-sla", description=__doc__)
    p.add_argument("--config", help="path to settings YAML (default: config/settings.yaml)")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("import-sqlite", help="import the legacy sqlite results DB (read-only)")
    sp.add_argument("path", nargs="?", default=str(DEFAULT_LEGACY_DB))
    sp.set_defaults(func=cmd_import_sqlite)

    sp = sub.add_parser("collect", help="run ONE speed test now and store it (real dataset)")
    sp.add_argument("--backend", default="speedtest-cli", choices=["speedtest-cli", "ookla-cli"])
    sp.set_defaults(func=cmd_collect)

    sp = sub.add_parser("synth", help="generate the labelled synthetic dataset")
    sp.add_argument("--days", type=int, default=365)
    sp.add_argument("--interval", type=int, default=10, help="minutes between tests")
    sp.add_argument("--start", default="2025-01-01")
    sp.add_argument("--seed", type=int, default=7)
    sp.set_defaults(func=cmd_synth)

    sp = sub.add_parser("transform", help="run dbt (staging -> marts) for a dataset")
    sp.add_argument("--dataset", choices=DATASETS, default="real")
    sp.add_argument("--dbt-command", default="build", choices=["build", "run", "test"])
    sp.set_defaults(func=cmd_transform)

    sp = sub.add_parser("analyze", help="changepoints, anomalies and SLA statistics")
    sp.add_argument("--dataset", choices=DATASETS, default="real")
    sp.set_defaults(func=cmd_analyze)

    sp = sub.add_parser("alert", help="evaluate alert rules over the latest analysis")
    sp.add_argument("--dataset", choices=DATASETS, default="real")
    sp.add_argument(
        "--lookback-days",
        type=int,
        default=0,
        help="only alert on events this recent (0 = whole history)",
    )
    sp.add_argument("--resend", action="store_true", help="ignore de-duplication state")
    sp.set_defaults(func=cmd_alert)

    sp = sub.add_parser("report", help="render the HTML report card + PNG charts into docs/")
    sp.add_argument("--dataset", choices=DATASETS, default="real")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("status", help="row counts and time span per dataset")
    sp.set_defaults(func=cmd_status)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(args.config)
    return args.func(settings, args)


if __name__ == "__main__":
    sys.exit(main())
