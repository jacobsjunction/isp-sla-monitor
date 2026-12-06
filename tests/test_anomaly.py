import numpy as np
import pandas as pd
import pytest

from isp_sla.analytics.anomaly import robust_zscore, seasonal_anomalies


def test_robust_z_ignores_outlier_influence():
    x = np.array([10, 11, 9, 10, 10, 11, 9, 1000.0])
    z = robust_zscore(x)
    assert z[-1] > 100
    assert np.all(np.abs(z[:-1]) < 2)


def test_robust_z_constant_and_mostly_constant():
    assert np.all(robust_zscore([5, 5, 5, 5]) == 0)
    z = robust_zscore([5, 5, 5, 5, 5, 50])  # MAD == 0 -> mean-AD fallback
    assert z[-1] > 3


def test_robust_z_handles_nan():
    z = robust_zscore([1.0, np.nan, 2.0, 3.0])
    assert np.isnan(z[1]) and np.isfinite(z[0])


def _diurnal_frame(days=21, seed=0):
    rng = np.random.default_rng(seed)
    ts = pd.date_range("2025-01-01", periods=days * 24, freq="h", tz="UTC")
    hour = ts.hour.to_numpy()
    dip = np.where((hour >= 19) & (hour <= 22), 0.7, 1.0)
    v = 300 * dip * rng.normal(1, 0.02, len(ts))
    return pd.DataFrame({"measured_at": ts, "hour_of_day": hour, "download_mbps": v})


def test_expected_evening_dip_not_flagged_but_offpeak_dip_is():
    df = _diurnal_frame()
    i = df.index[(df["hour_of_day"] == 3)][10]
    df.loc[i, "download_mbps"] = 210.0  # an evening-like value at 3am
    out = seasonal_anomalies(df)
    flagged = out[out["is_anomaly"]]
    assert i in flagged.index
    assert flagged.loc[i, "direction"] == "low"
    # evening hours by themselves must not be flagged
    assert not out.loc[
        out["hour_of_day"].between(19, 22) & ~out.index.isin([i]), "is_anomaly"
    ].any()


def test_falls_back_to_trend_only_for_sparse_daily_tests():
    ts = pd.date_range("2025-01-01 12:00", periods=60, freq="D", tz="UTC")
    v = np.full(60, 300.0) + np.random.default_rng(1).normal(0, 3, 60)
    v[30] = 40.0
    df = pd.DataFrame({"measured_at": ts, "hour_of_day": 12, "download_mbps": v})
    out = seasonal_anomalies(df)
    assert (out["seasonal"] == 0).all()
    assert out.loc[30, "is_anomaly"] and out["is_anomaly"].sum() == 1


@pytest.mark.parametrize("n", [0, 1])
def test_tiny_inputs(n):
    df = pd.DataFrame(
        {
            "measured_at": pd.date_range("2025-01-01", periods=n, tz="UTC"),
            "hour_of_day": 0,
            "download_mbps": [100.0] * n,
        }
    )
    out = seasonal_anomalies(df)
    assert len(out) == n


def test_small_wobble_on_stable_line_is_not_anomalous():
    ts = pd.date_range("2025-01-01 12:00", periods=40, freq="D", tz="UTC")
    v = np.tile([303.0, 304.0, 302.0, 303.0], 10)
    v[20] = 285.0  # huge z (MAD ~ 0.7) but only a 6% dip
    df = pd.DataFrame({"measured_at": ts, "hour_of_day": 12, "download_mbps": v})
    out = seasonal_anomalies(df)
    assert abs(out.loc[20, "z"]) > 3.5 and not out.loc[20, "is_anomaly"]
