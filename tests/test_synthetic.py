import numpy as np
import pandas as pd

from isp_sla.synthetic import SyntheticSpec, generate


def test_deterministic_for_seed():
    a, _ = generate(SyntheticSpec(days=10, seed=3))
    b, _ = generate(SyntheticSpec(days=10, seed=3))
    pd.testing.assert_frame_equal(a.drop(columns="ingested_at"), b.drop(columns="ingested_at"))


def test_shape_labels_and_unique_ids():
    df, _ = generate(SyntheticSpec(days=7, interval_minutes=30))
    assert len(df) == 7 * 48
    assert (df["source"] == "synthetic").all()
    assert df["measurement_id"].is_unique


def test_evening_is_slower_than_early_morning():
    df, _ = generate(SyntheticSpec(days=28, degrade_at_frac=1.0, anomaly_rate=0))
    ok = df[df["status"] == "ok"]
    hour = ok["measured_at"].dt.hour
    assert (
        ok.loc[hour.between(20, 21), "download_mbps"].median()
        < 0.85 * ok.loc[hour.between(3, 5), "download_mbps"].median()
    )


def test_degradation_and_outages_present():
    spec = SyntheticSpec(days=60, outages_per_30_days=3, seed=11)
    df, truth = generate(spec)
    ok = df[df["status"] == "ok"]
    before = ok.loc[ok["measured_at"] < truth.changepoint, "download_mbps"].median()
    after = ok.loc[ok["measured_at"] >= truth.changepoint, "download_mbps"].median()
    assert after / before < 0.75
    assert truth.outages, "expected at least one outage"
    s, e = truth.outages[0]
    inside = df[(df["measured_at"] >= s) & (df["measured_at"] < e)]
    assert (inside["status"] == "failed").all()
    assert inside["download_mbps"].isna().all()


def test_never_exceeds_line_rate_by_much():
    df, _ = generate(SyntheticSpec(days=5))
    assert np.nanmax(df["download_mbps"]) <= 300 * 1.04 + 1e-9
