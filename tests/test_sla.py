from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from isp_sla.analytics.sla import (
    Estimate,
    assess,
    block_bootstrap,
    required_n,
    statement,
    wilson_interval,
)
from isp_sla.config import Plan


def test_wilson_known_values():
    lo, hi = wilson_interval(8, 10, 0.95)
    assert lo == pytest.approx(0.4902, abs=1e-3) and hi == pytest.approx(0.9433, abs=1e-3)
    assert wilson_interval(0, 0) == (0.0, 1.0)
    lo, hi = wilson_interval(10, 10)
    assert hi == 1.0 and lo > 0.6


def test_wilson_coverage_simulation():
    rng = np.random.default_rng(0)
    p, n, hits = 0.85, 60, 0
    for _ in range(2000):
        lo, hi = wilson_interval(int(rng.binomial(n, p)), n)
        hits += lo <= p <= hi
    assert 0.93 <= hits / 2000 <= 0.975


def test_block_bootstrap_is_wider_for_correlated_blocks():
    rng = np.random.default_rng(1)
    day_effect = np.repeat(rng.normal(0, 1, 30), 20)
    values = day_effect + rng.normal(0, 0.1, 600)
    blocks = np.repeat(np.arange(30), 20)
    iid = block_bootstrap(values, None, np.mean, 500)
    blk = block_bootstrap(values, blocks, np.mean, 500)
    assert (blk[1] - blk[0]) > 2 * (iid[1] - iid[0])


def test_required_n_monotone_in_margin():
    assert required_n(0.9, 0.02) > required_n(0.9, 0.05) > 0


def test_verdicts():
    assert Estimate("x", 0.5, 0.4, 0.6, 100, 30, 0.9).verdict == "breach"
    assert Estimate("x", 0.97, 0.92, 0.99, 100, 30, 0.9).verdict == "compliant"
    e = Estimate("x", 0.88, 0.8, 0.95, 100, 30, 0.9)
    assert e.verdict == "inconclusive"
    assert "cannot" in statement(e)


def _frame(values, start=datetime(2025, 1, 1, 12, tzinfo=UTC)):
    up = [np.nan if np.isnan(v) else 100.0 for v in values]  # failed tests have no upload
    return pd.DataFrame(
        {
            "measured_at": [start + timedelta(days=i) for i in range(len(values))],
            "download_mbps": values,
            "upload_mbps": up,
        }
    )


def test_assess_counts_failures_as_misses():
    df = _frame([290.0] * 18 + [np.nan, 10.0])
    out = assess(df, Plan(download_mbps=300, upload_mbps=100), resamples=200)
    pr = out["download_pass_rate"]
    assert pr.estimate == pytest.approx(0.9) and pr.n == 20
    assert pr.ci_low < 0.9 < pr.ci_high
    assert out["download_p50_mbps"].n == 19
    assert out["upload_pass_rate"].estimate == pytest.approx(19 / 20)


def test_assess_clear_breach_on_large_sample():
    df = _frame([150.0] * 200)
    pr = assess(df, Plan(), resamples=200)["download_pass_rate"]
    assert pr.verdict == "breach"
