"""Score the detectors against the synthetic generator's ground truth.

Only meaningful for the synthetic dataset, where the true changepoint and
outage windows are known. This is what justifies trusting the same detectors
on real data, where no ground truth exists.
"""

from __future__ import annotations

from datetime import timedelta

import pandas as pd


def _ts(x) -> pd.Timestamp:
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def score(
    analysis: dict,
    truth: dict,
    min_tests: int = 2,
    tolerance: timedelta = timedelta(minutes=15),
    cp_tolerance_days: int = 2,
) -> dict:
    windows = [o for o in analysis.get("outages", []) if o["n_down_tests"] >= min_tests]
    planted = [(_ts(s), _ts(e)) for s, e in truth.get("outages", [])]

    def overlaps(o, s, e) -> bool:
        return _ts(o["started_at"]) <= e + tolerance and _ts(o["ended_at"]) >= s - tolerance

    detected = sum(any(overlaps(o, s, e) for o in windows) for s, e in planted)
    false_pos = sum(not any(overlaps(o, s, e) for s, e in planted) for o in windows)
    cp_true = _ts(truth["changepoint"])
    drops = [s for s in analysis.get("level_shifts", []) if s["change_pct"] < 0]
    cp_err = min((abs((_ts(s["at"]) - cp_true).days) for s in drops), default=None)
    return {
        "planted_outages": len(planted),
        "detected_outages": detected,
        "outage_recall": detected / len(planted) if planted else None,
        "false_positive_windows": false_pos,
        "single_test_failures_ignored": sum(
            1 for o in analysis.get("outages", []) if o["n_down_tests"] < min_tests
        ),
        "changepoint_true": cp_true.date().isoformat(),
        "changepoint_error_days": cp_err,
        "changepoint_found": cp_err is not None and cp_err <= cp_tolerance_days,
    }
