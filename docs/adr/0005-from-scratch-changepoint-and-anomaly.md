# 0005 — From-scratch PELT/CUSUM and robust anomalies, with practical-significance gates

**Status:** Accepted

## Context

`ruptures` and `statsmodels` would provide changepoint detection and STL, but
both add heavy, compiled dependencies on an ARM single-board computer. The
algorithms needed are small and worth owning: they are the analytical core of
the project.

## Decision

* **PELT** (Killick et al., 2012) with a Gaussian change-in-mean cost on the
  daily median, noise scale from the MAD of first differences (robust to the
  shifts being detected), and a penalty of 3·log *n* (heavier than BIC because
  daily speeds are autocorrelated). Correctness is verified against an unpruned
  O(n²) optimal-partitioning reference on 20 random series.
* Before segmentation the series is **winsorised against a local rolling
  median**. A global clip fails after a genuine shift, because the global median
  sits between regimes.
* **Practical significance**: adjacent segments whose medians differ by less
  than 5% are merged. On the real line (integer Mbit/s, very low noise) PELT
  correctly finds a 306 → 301 Mbit/s shift that nobody would call a degradation.
* **CUSUM** (two-sided, *k* = 0.5σ, *h* = 5σ) is the streaming early-warning
  detector. Increments are Huber-clipped at 3σ so one catastrophic test cannot
  alarm on its own, σ is floored at 5% of the level, and the detector re-arms
  after an alarm. Without these changes the real data produced an alarm almost
  every day.
* **Anomalies**: robust z-score of residuals after a rolling-median trend and an
  hour-of-day seasonal median (an STL-style decomposition). Seasonality is used
  only when every hour bucket has enough data, and an anomaly must also deviate
  by ≥ 20% from expectation.

## Consequences

* No compiled analytics dependencies beyond numpy/pandas.
* Each robustness choice is backed by a failing case found on real data and a
  regression test.
* The Gaussian mean-change cost does not model variance-only changes, for
  example a line that becomes erratic without its median moving. A
  variance-change cost would be the next addition.
