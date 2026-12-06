import numpy as np
import pandas as pd
import pytest

from isp_sla.analytics.changepoint import cusum, detect_level_shifts, pelt, robust_sigma


def brute_force_optimal(x, penalty, min_size, sigma):
    """O(n^2) dynamic programme without pruning -- PELT must match it exactly."""
    z = np.asarray(x) / sigma
    n = len(z)
    f = np.full(n + 1, np.inf)
    f[0] = -penalty
    last = np.zeros(n + 1, dtype=int)
    for t in range(1, n + 1):
        for s in range(t):
            if t - s < min_size or not np.isfinite(f[s]):
                continue
            seg = z[s:t]
            v = f[s] + ((seg - seg.mean()) ** 2).sum() + penalty
            if v < f[t]:
                f[t], last[t] = v, s
    cps, t = [], n
    while t > 0:
        if last[t] > 0:
            cps.append(int(last[t]))
        t = last[t]
    return sorted(cps)


def test_pelt_finds_single_step():
    rng = np.random.default_rng(0)
    x = np.concatenate([rng.normal(300, 10, 60), rng.normal(200, 10, 40)])
    cps = pelt(x, min_size=5)
    assert len(cps) == 1 and abs(cps[0] - 60) <= 2


def test_pelt_no_change_on_stationary_noise():
    rng = np.random.default_rng(1)
    assert pelt(rng.normal(0, 1, 300), min_size=5) == []


def test_pelt_multiple_steps():
    rng = np.random.default_rng(2)
    x = np.concatenate([rng.normal(m, 1, 50) for m in (0, 5, 0, -5)])
    cps = pelt(x, min_size=5)
    assert len(cps) == 3
    assert all(abs(a - b) <= 2 for a, b in zip(cps, [50, 100, 150], strict=True))


@pytest.mark.parametrize("seed", range(20))
def test_pelt_pruning_is_exact(seed):
    rng = np.random.default_rng(seed)
    x = np.concatenate([rng.normal(rng.uniform(-3, 3), 1, rng.integers(8, 25)) for _ in range(4)])
    sigma = robust_sigma(x)
    pen = 2 * np.log(len(x))
    assert pelt(x, penalty=pen, min_size=4, sigma=sigma) == brute_force_optimal(x, pen, 4, sigma)


def test_pelt_short_series():
    assert pelt(np.array([1.0, 2.0]), min_size=2) == []


def test_cusum_detects_downward_shift_quickly_and_not_before():
    rng = np.random.default_rng(3)
    x = np.concatenate([rng.normal(300, 10, 100), rng.normal(280, 10, 100)])  # -2 sigma
    alarms = cusum(x, warmup=50)
    downs = [a for a in alarms if a.direction == "down"]
    assert downs, "expected a downward alarm"
    assert 100 <= downs[0].index <= 115


def test_cusum_in_control_is_quiet():
    rng = np.random.default_rng(4)
    assert cusum(rng.normal(100, 1, 200), target=100, sigma=1, min_rel_sigma=0) == []


def test_cusum_single_outliers_do_not_alarm_but_sustained_shift_alarms_once():
    x = np.full(100, 300.0)
    x[[20, 50, 80]] = 15.0
    assert cusum(x, warmup=10) == []
    y = np.concatenate([np.full(50, 300.0), np.full(50, 150.0)])
    alarms = cusum(y, warmup=10)
    assert len(alarms) == 1 and alarms[0].direction == "down" and 50 <= alarms[0].index <= 53


def test_detect_level_shifts_is_robust_to_single_outliers():
    idx = pd.date_range("2025-01-01", periods=120, freq="D")
    rng = np.random.default_rng(5)
    x = np.concatenate([rng.normal(300, 8, 80), rng.normal(220, 8, 40)])
    x[[10, 30, 50]] = 15.0  # isolated catastrophic tests
    segs, shifts = detect_level_shifts(pd.Series(x, index=idx), min_segment=7)
    assert len(shifts) == 1
    assert abs((shifts[0].at - idx[80]).days) <= 2
    assert shifts[0].change_pct == pytest.approx(-26.7, abs=4)
    assert sum(s.n for s in segs) == 120


def test_immaterial_shifts_are_merged():
    idx = pd.date_range("2025-01-01", periods=60, freq="D")
    x = np.array([306.0] * 30 + [301.0] * 30)  # statistically clear, practically trivial
    x += np.tile([0.0, 1.0, -1.0], 20)
    _, shifts = detect_level_shifts(pd.Series(x, index=idx), min_segment=7, min_effect_pct=5)
    assert shifts == []
    _, shifts = detect_level_shifts(pd.Series(x, index=idx), min_segment=7, min_effect_pct=0)
    assert len(shifts) == 1
