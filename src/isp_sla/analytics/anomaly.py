"""Anomaly detection for individual speed tests.

Two layers:

1. :func:`robust_zscore` -- median/MAD z-score (Iglewicz & Hoaglin), with a
   mean-absolute-deviation fallback when more than half the values are equal.
2. :func:`seasonal_anomalies` -- a robust STL-style decomposition
   ``x = trend + seasonal + residual`` where *trend* is a time-based rolling
   median and *seasonal* is the median detrended value for the test's
   hour-of-day bucket. Scoring residuals rather than raw values means the
   expected evening dip is not flagged, but a 03:00 dip is.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

MAD_TO_SIGMA = 0.6745


def robust_zscore(x: np.ndarray | pd.Series) -> np.ndarray:
    v = np.asarray(x, dtype=float)
    finite = v[np.isfinite(v)]
    if finite.size == 0:
        return np.full_like(v, np.nan)
    med = np.median(finite)
    mad = np.median(np.abs(finite - med))
    if mad > 0:
        return MAD_TO_SIGMA * (v - med) / mad
    meanad = np.mean(np.abs(finite - med))
    if meanad > 0:
        return (v - med) / (1.253314 * meanad)
    return np.zeros_like(v)


def seasonal_anomalies(
    df: pd.DataFrame,
    value_col: str = "download_mbps",
    time_col: str = "measured_at",
    season_col: str | None = "hour_of_day",
    trend_window: str = "7D",
    threshold: float = 3.5,
    min_season_obs: int = 5,
    min_relative_change: float = 0.2,
) -> pd.DataFrame:
    """Return ``df`` (completed tests only) with trend/seasonal/residual/z/is_anomaly.

    A test is anomalous only if it is both *statistically* unusual
    (``|z| > threshold``) and *practically* different from expectation
    (``|residual| >= min_relative_change x expected``) -- on a very stable line
    the MAD is tiny and a 5% wobble would otherwise score |z| > 3.5.

    Seasonal adjustment is skipped automatically when the buckets are too thin
    (e.g. one test a day at noon), falling back to trend-only residuals.
    """
    d = df.loc[df[value_col].notna()].sort_values(time_col).copy()
    if d.empty:
        return d.assign(trend=[], seasonal=[], residual=[], z=[], is_anomaly=[], direction=[])
    s = d.set_index(time_col)[value_col]
    trend = s.rolling(trend_window, center=True, min_periods=1).median()
    d["trend"] = trend.to_numpy()
    detrended = d[value_col] - d["trend"]

    use_season = (
        season_col is not None
        and season_col in d.columns
        and d[season_col].nunique(dropna=True) >= 2
        and d.groupby(season_col).size().min() >= min_season_obs
    )
    if use_season:
        d["seasonal"] = detrended.groupby(d[season_col]).transform("median")
    else:
        d["seasonal"] = 0.0
    d["residual"] = detrended - d["seasonal"]
    d["z"] = robust_zscore(d["residual"])
    expected = (d["trend"] + d["seasonal"]).abs().clip(lower=1e-9)
    d["is_anomaly"] = (d["z"].abs() > threshold) & (
        d["residual"].abs() >= min_relative_change * expected
    )
    d["direction"] = np.where(d["z"] < 0, "low", "high")
    return d
