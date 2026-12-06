"""Changepoint detection implemented from first principles.

* :func:`pelt` -- exact optimal segmentation (Killick, Fearnhead & Eckley 2012)
  for changes in mean under a Gaussian cost, with pruning so the expected run
  time is linear in ``n``.
* :func:`cusum` -- Page's two-sided CUSUM, the streaming detector used by the
  alerting layer to raise a degradation alarm as soon as evidence accumulates.
* :func:`detect_level_shifts` -- the pragmatic wrapper used on daily medians:
  robust scale estimate, winsorising (so a single bad test cannot create a
  "regime"), PELT, then per-segment summaries.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np
import pandas as pd


def robust_sigma(x: np.ndarray) -> float:
    """Noise scale from the MAD of first differences (insensitive to level shifts)."""
    x = np.asarray(x, dtype=float)
    if len(x) < 3:
        return float(np.std(x)) or 1.0
    d = np.diff(x)
    mad = np.median(np.abs(d - np.median(d)))
    sigma = 1.4826 * mad / np.sqrt(2)
    if sigma <= 0:
        sigma = float(np.std(x)) or 1.0
    return float(sigma)


def pelt(
    x: np.ndarray, penalty: float | None = None, min_size: int = 2, sigma: float | None = None
) -> list[int]:
    """Return changepoint indices (start index of each new segment, excluding 0).

    Cost of a segment is its residual sum of squares / sigma^2, so the default
    penalty ``2 * log(n)`` is on the scale of a BIC-style log-likelihood term.
    """
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 2 * min_size:
        return []
    sigma = sigma or robust_sigma(x)
    z = x / sigma
    penalty = 2.0 * np.log(n) if penalty is None else penalty
    s1 = np.concatenate([[0.0], np.cumsum(z)])
    s2 = np.concatenate([[0.0], np.cumsum(z * z)])

    def cost(s: np.ndarray, t: int) -> np.ndarray:
        m = t - s
        return (s2[t] - s2[s]) - (s1[t] - s1[s]) ** 2 / m

    f = np.full(n + 1, np.inf)
    f[0] = -penalty
    last = np.zeros(n + 1, dtype=int)
    candidates = np.array([0])
    for t in range(min_size, n + 1):
        admissible = candidates[t - candidates >= min_size]
        if admissible.size:
            vals = f[admissible] + cost(admissible, t) + penalty
            i = int(np.argmin(vals))
            f[t], last[t] = vals[i], admissible[i]
            # prune: s can never be optimal again if F(s)+C(s,t) > F(t)
            keep_adm = f[admissible] + cost(admissible, t) <= f[t]
            not_adm = candidates[t - candidates < min_size]
            candidates = np.concatenate([admissible[keep_adm], not_adm])
        if np.isfinite(f[t]):
            candidates = np.append(candidates, t)  # t may start a future segment
    cps: list[int] = []
    t = n
    while t > 0:
        s = int(last[t])
        if s > 0:
            cps.append(s)
        t = s
    return sorted(cps)


@dataclass(frozen=True)
class CusumAlarm:
    index: int
    direction: str  # "down" | "up"
    statistic: float


def cusum(
    x: np.ndarray,
    target: float | None = None,
    sigma: float | None = None,
    k: float = 0.5,
    h: float = 5.0,
    warmup: int = 10,
    clip: float | None = 3.0,
    min_rel_sigma: float = 0.05,
    rewarm: int = 5,
) -> list[CusumAlarm]:
    """Two-sided Page CUSUM on standardised data.

    ``k`` (slack) and ``h`` (threshold) are in units of sigma; with Gaussian
    data the defaults give an in-control ARL of ~465 and detect a 1-sigma shift
    in ~10 samples. Two robustness tweaks for speed-test data:

    * increments are Huber-clipped at ``clip`` sigma, so a single catastrophic
      test cannot alarm by itself (with clip=3, h=5 it takes >= 3 bad samples);
    * sigma is floored at ``min_rel_sigma`` x target, because a line that
      reports near-constant integer speeds would otherwise have sigma ~ 1 Mbit/s.

    After an alarm the detector pauses for ``rewarm`` samples and re-anchors on
    their median, so one sustained shift produces one alarm, not one per sample.
    """
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        return []
    ref = x[: max(warmup, 1)]
    target = float(np.median(ref)) if target is None else target
    sigma = sigma or robust_sigma(ref if len(ref) >= 3 else x)
    sigma = max(sigma, min_rel_sigma * abs(target), 1e-9)
    alarms: list[CusumAlarm] = []
    hi = lo = 0.0
    paused_until = -1
    for i, v in enumerate(x):
        if i < paused_until:
            continue
        if i == paused_until:
            target = float(np.median(x[i - rewarm + 1 : i + 1]))
            continue
        zv = (v - target) / sigma
        if clip is not None:
            zv = float(np.clip(zv, -clip, clip))
        hi = max(0.0, hi + zv - k)
        lo = max(0.0, lo - zv - k)
        if lo > h or hi > h:
            alarms.append(CusumAlarm(i, "down" if lo > h else "up", max(lo, hi)))
            hi = lo = 0.0
            paused_until = i + rewarm
    return alarms


@dataclass(frozen=True)
class Segment:
    start: pd.Timestamp
    end: pd.Timestamp
    n: int
    median: float
    mean: float


@dataclass(frozen=True)
class LevelShift:
    at: pd.Timestamp
    before_median: float
    after_median: float

    @property
    def change_pct(self) -> float:
        return 100.0 * (self.after_median - self.before_median) / self.before_median


def _winsorize_local(x: np.ndarray, window: int, k: float) -> np.ndarray:
    """Clip residuals from a centred rolling median at ``k`` robust sigmas.

    A global clip would be wrong here: after a genuine level shift the global
    median sits between regimes. Clipping against the *local* median removes
    isolated bad tests while leaving sustained shifts intact.
    """
    rm = pd.Series(x).rolling(window, center=True, min_periods=1).median().to_numpy()
    resid = x - rm
    scale = 1.4826 * np.median(np.abs(resid - np.median(resid)))
    if scale <= 0:
        return x
    return rm + np.clip(resid, -k * scale, k * scale)


def _merge_immaterial(x: np.ndarray, cps: list[int], min_effect_pct: float) -> list[int]:
    """Drop the weakest changepoint while any adjacent segments differ by < min_effect_pct.

    With integer-valued, low-noise data PELT will (correctly) find statistically
    real 1-2% shifts that nobody would call a degradation; this enforces
    practical significance on top of statistical significance.
    """
    cps = list(cps)
    while cps:
        bounds = [0, *cps, len(x)]
        meds = [np.median(x[a:b]) for a, b in itertools.pairwise(bounds)]
        effects = [
            abs(meds[i + 1] - meds[i]) / max(abs(meds[i]), 1e-9) * 100 for i in range(len(cps))
        ]
        i = int(np.argmin(effects))
        if effects[i] >= min_effect_pct:
            break
        cps.pop(i)
    return cps


def detect_level_shifts(
    series: pd.Series,
    min_segment: int = 7,
    penalty: float | None = None,
    winsorize_k: float = 3.0,
    min_effect_pct: float = 5.0,
) -> tuple[list[Segment], list[LevelShift]]:
    """Segment a (time-indexed) series and describe each material level shift."""
    s = series.dropna().sort_index()
    if s.empty:
        return [], []
    x = s.to_numpy(dtype=float)
    xw = _winsorize_local(x, window=2 * min_segment + 1, k=winsorize_k) if winsorize_k else x
    sigma = robust_sigma(xw)
    # a slightly heavier penalty than BIC: daily speed data is autocorrelated
    penalty = 3.0 * np.log(len(x)) if penalty is None else penalty
    cps = pelt(xw, penalty=penalty, min_size=min_segment, sigma=sigma)
    cps = _merge_immaterial(x, cps, min_effect_pct)
    bounds = [0, *cps, len(x)]
    segments = [
        Segment(s.index[a], s.index[b - 1], b - a, float(np.median(x[a:b])), float(np.mean(x[a:b])))
        for a, b in itertools.pairwise(bounds)
    ]
    shifts = [
        LevelShift(segments[i + 1].start, segments[i].median, segments[i + 1].median)
        for i in range(len(segments) - 1)
    ]
    return segments, shifts
