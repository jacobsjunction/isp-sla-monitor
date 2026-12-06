"""Clearly-labelled synthetic speed-test generator for scale demos and tests.

Every row is tagged ``source="synthetic"`` and is written only to the
``synthetic`` dataset, so it can never be mistaken for (or mixed with) real
measurements.

The model is intentionally simple but has the features the pipeline needs to
find:

* **diurnal congestion** -- an evening dip (peak ~20:30 local) that is deeper at
  weekends, plus a latency bump at the same time;
* **outages** -- a Poisson process of outage windows with log-normal durations;
  every test inside a window fails;
* **a degradation changepoint** -- from ``degrade_at_frac`` of the way through,
  the line delivers ``degrade_factor`` x its former throughput;
* **noise and anomalies** -- log-normal per-test noise, sporadic deep dips and a
  small rate of unrelated test failures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from isp_sla.schema import COLUMNS, STATUS_FAILED, STATUS_OK, conform, make_measurement_id

SOURCE = "synthetic"


@dataclass(frozen=True)
class SyntheticSpec:
    start: datetime = datetime(2025, 1, 1, tzinfo=UTC)
    days: int = 180
    interval_minutes: int = 15
    advertised_down_mbps: float = 300.0
    advertised_up_mbps: float = 300.0
    healthy_fraction: float = 0.96  # median delivered / advertised when healthy
    evening_dip_weekday: float = 0.28
    evening_dip_weekend: float = 0.38
    degrade_at_frac: float = 0.6
    degrade_factor: float = 0.62
    outages_per_30_days: float = 2.0
    outage_median_minutes: float = 75.0
    anomaly_rate: float = 0.01
    random_failure_rate: float = 0.002
    seed: int = 7


@dataclass
class GroundTruth:
    changepoint: datetime
    outages: list[tuple[datetime, datetime]] = field(default_factory=list)


def _congestion(hours: np.ndarray, weekend: np.ndarray, spec: SyntheticSpec) -> np.ndarray:
    """0..1 congestion index peaking at 20:30, wrapped around midnight."""
    d = np.abs(((hours - 20.5) + 12) % 24 - 12)
    evening = np.exp(-0.5 * (d / 1.8) ** 2)
    # weekends also see a gentler afternoon shoulder
    afternoon = np.exp(-0.5 * (np.abs(hours - 15.0) / 2.5) ** 2) * 0.35 * weekend
    depth = np.where(weekend, spec.evening_dip_weekend, spec.evening_dip_weekday)
    return np.clip(depth * evening + depth * afternoon, 0, 0.9)


def generate(spec: SyntheticSpec | None = None) -> tuple[pd.DataFrame, GroundTruth]:
    spec = spec or SyntheticSpec()
    rng = np.random.default_rng(spec.seed)
    n = int(spec.days * 24 * 60 / spec.interval_minutes)
    offsets = np.arange(n) * spec.interval_minutes
    jitter_s = rng.integers(0, 60, size=n)  # tests never start exactly on the minute
    ts = pd.DatetimeIndex(
        [
            spec.start + timedelta(minutes=int(o), seconds=int(j))
            for o, j in zip(offsets, jitter_s, strict=True)
        ]
    )
    hours = np.asarray(ts.hour + ts.minute / 60, dtype=float)
    weekend = np.asarray(ts.day_of_week >= 5)
    cong = _congestion(hours, weekend, spec)

    changepoint = spec.start + timedelta(days=spec.days * spec.degrade_at_frac)
    degraded = np.asarray(ts >= changepoint)
    level = np.where(degraded, spec.degrade_factor, 1.0)

    down = (
        spec.advertised_down_mbps
        * spec.healthy_fraction
        * level
        * (1 - cong)
        * rng.lognormal(0, 0.07, n)
    )
    up = (
        spec.advertised_up_mbps
        * spec.healthy_fraction
        * np.where(degraded, 0.85, 1.0)
        * (1 - 0.4 * cong)
        * rng.lognormal(0, 0.05, n)
    )
    ping = 5.5 + 14 * cong + rng.gamma(2.0, 0.6, n) + np.where(degraded, 3.0, 0.0)
    jitter = 0.4 + 4 * cong + rng.gamma(1.5, 0.3, n)

    anomalies = rng.random(n) < spec.anomaly_rate
    down[anomalies] *= rng.uniform(0.08, 0.45, anomalies.sum())
    ping[anomalies] *= rng.uniform(2, 6, anomalies.sum())
    down = np.minimum(down, spec.advertised_down_mbps * 1.04)
    up = np.minimum(up, spec.advertised_up_mbps * 1.04)

    # outages: Poisson count, uniform starts, log-normal durations
    n_out = rng.poisson(spec.outages_per_30_days * spec.days / 30)
    outages: list[tuple[datetime, datetime]] = []
    failed = rng.random(n) < spec.random_failure_rate
    for _ in range(n_out):
        s = spec.start + timedelta(minutes=float(rng.uniform(0, spec.days * 1440)))
        dur = timedelta(
            minutes=float(np.clip(rng.lognormal(np.log(spec.outage_median_minutes), 0.8), 20, 720))
        )
        outages.append((s, s + dur))
        failed |= np.asarray((ts >= s) & (ts < s + dur))
    outages.sort()

    df = pd.DataFrame(
        {
            "measured_at": ts,
            "source": SOURCE,
            "status": np.where(failed, STATUS_FAILED, STATUS_OK),
            "download_mbps": np.where(failed, np.nan, down.round(2)),
            "upload_mbps": np.where(failed, np.nan, up.round(2)),
            "ping_ms": np.where(failed, np.nan, ping.round(2)),
            "jitter_ms": np.where(failed, np.nan, jitter.round(2)),
            "packet_loss_pct": np.where(
                failed, np.nan, np.round(rng.exponential(0.05, n) * cong, 3)
            ),
            "error": np.where(failed, "synthetic: no route to test server", None),
            "ingested_at": datetime.now(UTC),
        }
    )
    df["measurement_id"] = [
        make_measurement_id(SOURCE, t.to_pydatetime()) for t in df["measured_at"]
    ]
    return conform(df[COLUMNS]), GroundTruth(changepoint=changepoint, outages=outages)
