"""Glue: run every analytic over one dataset and persist a JSON summary.

Inputs are the lake (raw measurements, for test-level statistics) and the dbt
marts in the dataset's DuckDB warehouse (daily rollups, outage windows and the
congestion profile), so SQL-shaped logic lives in dbt and statistics live here.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from isp_sla.analytics.anomaly import seasonal_anomalies
from isp_sla.analytics.changepoint import cusum, detect_level_shifts
from isp_sla.analytics.sla import assess, statement
from isp_sla.config import Settings
from isp_sla.storage import ParquetLake


@dataclass
class AnalysisResult:
    dataset: str
    generated_at: str
    n_tests: int
    n_failed: int
    first_test: str | None
    last_test: str | None
    plan: dict[str, Any]
    sla: dict[str, dict] = field(default_factory=dict)
    statements: dict[str, str] = field(default_factory=dict)
    segments: list[dict] = field(default_factory=list)
    level_shifts: list[dict] = field(default_factory=list)
    cusum_alarms: list[dict] = field(default_factory=list)
    anomalies: list[dict] = field(default_factory=list)
    outages: list[dict] = field(default_factory=list)
    congestion: dict[str, Any] = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)


def read_mart(settings: Settings, dataset: str, name: str) -> pd.DataFrame:
    path = settings.warehouse_path(dataset)
    if not path.exists():
        raise FileNotFoundError(f"{path} missing: run `isp-sla transform --dataset {dataset}`")
    con = duckdb.connect(str(path), read_only=True)
    try:
        con.execute(f"set TimeZone = '{settings.timezone}'")
        return con.execute(f"select * from marts.{name}").df()
    finally:
        con.close()


def _iso(ts) -> str:
    return pd.Timestamp(ts).isoformat()


def run_analysis(settings: Settings, dataset: str) -> AnalysisResult:
    a = settings.analytics
    raw = ParquetLake(settings.lake_dir(dataset)).read()
    daily = read_mart(settings, dataset, "fct_speed_daily")
    outages = read_mart(settings, dataset, "fct_outage_windows")
    profile = read_mart(settings, dataset, "mart_congestion_profile")

    res = AnalysisResult(
        dataset=dataset,
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        n_tests=len(raw),
        n_failed=int((raw["status"] == "failed").sum()),
        first_test=_iso(raw["measured_at"].min()) if len(raw) else None,
        last_test=_iso(raw["measured_at"].max()) if len(raw) else None,
        plan=asdict(settings.plan),
    )

    # --- SLA with uncertainty ------------------------------------------------
    est = assess(raw, settings.plan, a.confidence, a.bootstrap_resamples, settings.timezone)
    res.sla = {k: v.as_dict() for k, v in est.items()}
    for k in ("download_pass_rate", "upload_pass_rate"):
        if k in est:
            res.statements[k] = statement(est[k], a.confidence)

    # --- changepoints on the daily median ------------------------------------
    series = daily.set_index("measured_date_local")["download_p50"].astype(float)
    series.index = pd.to_datetime(series.index)
    segs, shifts = detect_level_shifts(series, min_segment=a.changepoint_min_segment_days)
    res.segments = [{**asdict(s), "start": _iso(s.start), "end": _iso(s.end)} for s in segs]
    res.level_shifts = [
        {
            "at": _iso(s.at),
            "before_median": s.before_median,
            "after_median": s.after_median,
            "change_pct": s.change_pct,
        }
        for s in shifts
    ]
    clean = series.dropna()
    for alarm in cusum(clean.to_numpy(), warmup=min(14, max(3, len(clean) // 4))):
        res.cusum_alarms.append(
            {
                "at": _iso(clean.index[alarm.index]),
                "direction": alarm.direction,
                "statistic": round(alarm.statistic, 2),
            }
        )

    # --- test-level anomalies --------------------------------------------------
    local = raw.assign(hour_of_day=raw["measured_at"].dt.tz_convert(settings.timezone).dt.hour)
    an = seasonal_anomalies(local, threshold=a.anomaly_z_threshold)
    flagged = an[an["is_anomaly"] & (an["direction"] == "low")]
    res.anomalies = [
        {
            "at": _iso(r.measured_at),
            "download_mbps": round(r.download_mbps, 1),
            "expected_mbps": round(r.trend + r.seasonal, 1),
            "z": round(r.z, 2),
        }
        for r in flagged.itertuples()
    ]

    # --- outages & congestion (from dbt marts) -------------------------------
    res.outages = [
        {
            "started_at": _iso(r.started_at),
            "ended_at": _iso(r.ended_at),
            "duration_minutes": round(float(r.duration_minutes), 1),
            "n_down_tests": int(r.n_down_tests),
            "ongoing": bool(r.ongoing),
        }
        for r in outages.itertuples()
    ]
    if len(profile):
        wk = profile[profile["day_type"] == "weekday"].sort_values("download_vs_offpeak")
        worst = wk.iloc[0] if len(wk) else profile.sort_values("download_vs_offpeak").iloc[0]
        ratio = worst["download_vs_offpeak"]
        res.congestion = {
            "worst_hour": int(worst["hour_of_day"]),
            "worst_hour_vs_offpeak": None if pd.isna(ratio) else float(ratio),
            "hours_observed": int(profile["hour_of_day"].nunique()),
            "offpeak_p50": None if pd.isna(worst["offpeak_p50"]) else float(worst["offpeak_p50"]),
        }

    # --- honesty -------------------------------------------------------------
    hours = res.congestion.get("hours_observed", 0)
    if hours < 12:
        res.caveats.append(
            f"Tests cover only {hours} distinct hour(s) of the day, so no time-of-day congestion "
            "profile can be estimated; schedule tests across the day to measure peak-hour speed."
        )
    if res.n_failed == 0:
        res.caveats.append(
            "No failed tests are recorded, so outage frequency cannot be estimated from this data "
            "(the legacy collector only stored successful tests)."
        )
    if len(raw) < 400:
        res.caveats.append(
            f"Only {len(raw)} tests: intervals are wide and short-lived degradations between "
            "tests are invisible."
        )
    res.caveats.append(
        "Speed tests measure the whole path (test host, home network, ISP, test server); a "
        "low result is not proof the ISP alone is at fault. Wired test hosts give fairer evidence."
    )
    return res


def write_analysis(settings: Settings, dataset: str, result: AnalysisResult) -> Path:
    path = settings.dataset_dir(dataset) / "analysis.json"
    path.write_text(result.to_json())
    return path


def load_analysis(settings: Settings, dataset: str) -> dict:
    return json.loads((settings.dataset_dir(dataset) / "analysis.json").read_text())
