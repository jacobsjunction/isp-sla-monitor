"""Render the "ISP report card" (HTML) and its PNG charts for one dataset."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape

from isp_sla.alerting.engine import AlertEngine, RuleContext, default_rules
from isp_sla.analysis import load_analysis, read_mart
from isp_sla.config import PROJECT_ROOT, Settings
from isp_sla.report import charts
from isp_sla.storage import ParquetLake

DOCS = PROJECT_ROOT / "docs"


def _grade(pass_rate: float, target: float) -> str:
    """Letter grade relative to the target pass rate (A = meets target)."""
    ratio = pass_rate / target
    for grade, cut in (("A", 1.0), ("B", 0.9), ("C", 0.75), ("D", 0.5)):
        if ratio >= cut:
            return grade
    return "F"


def build_report(settings: Settings, dataset: str, docs_dir: Path = DOCS) -> Path:
    analysis = load_analysis(settings, dataset)
    raw = ParquetLake(settings.lake_dir(dataset)).read()
    daily = read_mart(settings, dataset, "fct_speed_daily")
    monthly = read_mart(settings, dataset, "mart_sla_monthly")
    profile = read_mart(settings, dataset, "mart_congestion_profile")
    plan = settings.plan
    img = docs_dir / "img"
    prefix = "real" if dataset == "real" else "synthetic"
    label = "real measurements" if dataset == "real" else "SYNTHETIC demo data"

    images = {
        "ecdf": charts.ecdf(raw, plan.download_threshold_mbps, plan.upload_threshold_mbps,
                            f"How often is the line below the SLA floor? ({label})",
                            img / f"{prefix}_ecdf.png"),
        "ci": charts.pass_rate_ci(analysis["sla"], plan.target_pass_rate,
                                  f"SLA pass rate with 95% CI ({label})",
                                  img / f"{prefix}_pass_rate_ci.png"),
    }  # fmt: skip
    if dataset == "real":
        images["timeline"] = charts.tests_over_time(
            raw,
            analysis["segments"],
            plan.download_threshold_mbps,
            plan.download_mbps,
            f"Every download test, with PELT segments ({label})",
            img / "real_tests_timeline.png",
        )
    else:
        images["timeline"] = charts.daily_bands(
            daily,
            analysis["outages"],
            [s["at"] for s in analysis["level_shifts"]],
            plan.download_threshold_mbps,
            f"Daily download p5/p50/p95 ({label})",
            img / "synthetic_daily_bands.png",
        )
        images["congestion"] = charts.congestion_profile(
            profile,
            plan.download_threshold_mbps,
            f"Time-of-day congestion ({label})",
            img / "synthetic_congestion.png",
        )

    ctx = RuleContext(settings, dataset, datetime.now(UTC))
    alerts = AlertEngine(default_rules(), sinks=[]).evaluate(analysis, ctx)

    validation = None
    truth_path = settings.dataset_dir(dataset) / "ground_truth.json"
    if dataset == "synthetic" and truth_path.exists():
        import json

        from isp_sla.validation import score

        validation = score(
            analysis,
            json.loads(truth_path.read_text()),
            min_tests=settings.alerting.outage_min_tests,
        )

    dl = analysis["sla"]["download_pass_rate"]
    env = Environment(
        loader=PackageLoader("isp_sla.report", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
    )
    html = env.get_template("report.html.j2").render(
        dataset=dataset,
        synthetic=dataset != "real",
        isp_name=settings.isp_name,
        plan=plan,
        a=analysis,
        grade=_grade(dl["estimate"], plan.target_pass_rate),
        monthly=monthly.to_dict("records"),
        alerts=[x for x in alerts if x.rule != "cusum"],
        validation=validation,
        n_cusum=sum(1 for x in alerts if x.rule == "cusum"),
        images={k: f"../img/{v.name}" for k, v in images.items()},
        generated=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    )
    out = docs_dir / "report" / ("index.html" if dataset == "real" else "synthetic-demo.html")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html)
    return out
