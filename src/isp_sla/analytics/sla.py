"""SLA inference with honest uncertainty.

The question an SLA report must answer is not "what fraction of my tests
passed?" but "what can I claim about the *line* from this sample?". With ~100
tests the difference matters, so every headline number carries an interval:

* pass rates use the **Wilson score interval** (well-behaved near 0/1 and at
  small n, unlike the Wald interval) *and* a **day-block bootstrap** that
  resamples whole days -- tests on the same evening are correlated, so treating
  them as independent would overstate certainty;
* medians / p5 use the day-block bootstrap (percentile method).

A verdict is only "breach" or "compliant" when the whole interval sits on one
side of the target; otherwise it is reported as "inconclusive" together with
roughly how many more tests would be needed.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from statistics import NormalDist

import numpy as np
import pandas as pd

from isp_sla.config import Plan


def z_for(confidence: float) -> float:
    return NormalDist().inv_cdf(0.5 + confidence / 2)


def wilson_interval(k: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    z = z_for(confidence)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def block_bootstrap(
    values: np.ndarray,
    blocks: np.ndarray | None,
    stat: Callable[[np.ndarray], float],
    n_resamples: int = 2000,
    confidence: float = 0.95,
    seed: int = 0,
) -> tuple[float, float]:
    """Percentile-bootstrap CI resampling whole blocks (e.g. days) with replacement."""
    values = np.asarray(values, dtype=float)
    if values.size == 0:
        return (math.nan, math.nan)
    rng = np.random.default_rng(seed)
    if blocks is None:
        groups = [values[i : i + 1] for i in range(values.size)]
    else:
        blocks = np.asarray(blocks)
        order = np.argsort(blocks, kind="stable")
        _, starts = np.unique(blocks[order], return_index=True)
        groups = np.split(values[order], starts[1:])
    m = len(groups)
    stats = np.empty(n_resamples)
    for i in range(n_resamples):
        pick = rng.integers(0, m, m)
        stats[i] = stat(np.concatenate([groups[j] for j in pick]))
    alpha = (1 - confidence) / 2
    lo, hi = np.nanquantile(stats, [alpha, 1 - alpha])
    return (float(lo), float(hi))


def required_n(p: float, margin: float, confidence: float = 0.95) -> int:
    """Tests needed for a +/-margin interval on a proportion near ``p`` (iid approx)."""
    p = min(max(p, 0.01), 0.99)
    z = z_for(confidence)
    return math.ceil(z * z * p * (1 - p) / (margin * margin))


@dataclass(frozen=True)
class Estimate:
    metric: str
    estimate: float
    ci_low: float
    ci_high: float
    n: int
    n_days: int
    target: float | None = None
    method: str = ""

    @property
    def verdict(self) -> str:
        if self.target is None:
            return "n/a"
        if self.ci_high < self.target:
            return "breach"
        if self.ci_low >= self.target:
            return "compliant"
        return "inconclusive"

    def as_dict(self) -> dict:
        return {**asdict(self), "verdict": self.verdict}


def _pass_rate_estimate(
    metric: str,
    flags: np.ndarray,
    days: np.ndarray,
    target: float,
    confidence: float,
    resamples: int,
) -> Estimate:
    k, n = int(flags.sum()), int(flags.size)
    w_lo, w_hi = wilson_interval(k, n, confidence)
    b_lo, b_hi = block_bootstrap(flags.astype(float), days, np.mean, resamples, confidence)
    # report the more conservative (wider) of the two intervals
    lo, hi = min(w_lo, b_lo), max(w_hi, b_hi)
    return Estimate(
        metric,
        k / n if n else math.nan,
        lo,
        hi,
        n,
        len(np.unique(days)),
        target,
        "max(Wilson, day-block bootstrap)",
    )


def assess(
    df: pd.DataFrame,
    plan: Plan,
    confidence: float = 0.95,
    resamples: int = 2000,
    timezone: str = "UTC",
) -> dict[str, Estimate]:
    """SLA estimates from canonical measurements (all statuses)."""
    if df.empty:
        return {}
    days = df["measured_at"].dt.tz_convert(timezone).dt.date.astype(str).to_numpy()
    down = df["download_mbps"].to_numpy(dtype=float)
    up = df["upload_mbps"].to_numpy(dtype=float)
    meets_down = np.nan_to_num(down, nan=-1) >= plan.download_threshold_mbps
    meets_up = np.nan_to_num(up, nan=-1) >= plan.upload_threshold_mbps

    out = {
        "download_pass_rate": _pass_rate_estimate(
            "download_pass_rate", meets_down, days, plan.target_pass_rate, confidence, resamples
        ),
        "upload_pass_rate": _pass_rate_estimate(
            "upload_pass_rate", meets_up, days, plan.target_pass_rate, confidence, resamples
        ),
    }
    ok = ~np.isnan(down)
    for name, fn, q in (
        ("download_p50_mbps", np.median, 0.5),
        ("download_p5_mbps", lambda a: np.quantile(a, 0.05), 0.05),
    ):
        lo, hi = block_bootstrap(down[ok], days[ok], fn, resamples, confidence)
        out[name] = Estimate(
            name,
            float(np.quantile(down[ok], q)),
            lo,
            hi,
            int(ok.sum()),
            len(np.unique(days[ok])),
            None,
            "day-block bootstrap",
        )
    up_ok = ~np.isnan(up)
    lo, hi = block_bootstrap(up[up_ok], days[up_ok], np.median, resamples, confidence)
    out["upload_p50_mbps"] = Estimate(
        "upload_p50_mbps",
        float(np.median(up[up_ok])),
        lo,
        hi,
        int(up_ok.sum()),
        len(np.unique(days[up_ok])),
        None,
        "day-block bootstrap",
    )
    return out


def statement(e: Estimate, confidence: float = 0.95) -> str:
    """One honest English sentence for a pass-rate estimate."""
    pct = lambda v: f"{100 * v:.0f}%"  # noqa: E731
    head = (
        f"{pct(e.estimate)} of {e.n} tests over {e.n_days} days met the threshold "
        f"({int(confidence * 100)}% CI {pct(e.ci_low)}-{pct(e.ci_high)})."
    )
    if e.target is None:
        return head
    if e.verdict == "breach":
        return head + f" Even the optimistic bound is below the {pct(e.target)} target: a breach."
    if e.verdict == "compliant":
        return head + f" The whole interval clears the {pct(e.target)} target."
    margin = max(abs(e.estimate - e.target), 0.02)
    need = required_n(e.estimate, margin, confidence)
    return head + (
        f" The interval straddles the {pct(e.target)} target, so the data cannot "
        f"yet settle it; roughly {need} independent tests would be needed."
    )
