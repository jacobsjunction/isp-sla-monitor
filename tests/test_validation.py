from isp_sla.validation import score

TRUTH = {
    "changepoint": "2025-08-08 00:00:00+00:00",
    "outages": [
        ["2025-02-01 10:00:00+00:00", "2025-02-01 11:00:00+00:00"],
        ["2025-03-01 10:00:00+00:00", "2025-03-01 10:30:00+00:00"],
    ],
}


def _o(s, e, n):
    return {"started_at": s, "ended_at": e, "n_down_tests": n}


def test_score_recall_false_positives_and_changepoint():
    analysis = {
        "outages": [
            _o("2025-02-01T10:05:00+00:00", "2025-02-01T11:05:00+00:00", 6),  # hit
            _o("2025-04-01T10:00:00+00:00", "2025-04-01T10:40:00+00:00", 3),  # false positive
            _o("2025-05-01T10:00:00+00:00", "2025-05-01T10:10:00+00:00", 1),  # ignored
        ],
        "level_shifts": [{"at": "2025-08-09T00:00:00", "change_pct": -38}],
    }
    s = score(analysis, TRUTH)
    assert s["detected_outages"] == 1 and s["outage_recall"] == 0.5
    assert s["false_positive_windows"] == 1 and s["single_test_failures_ignored"] == 1
    assert s["changepoint_error_days"] == 1 and s["changepoint_found"]


def test_score_without_drops():
    s = score({"outages": [], "level_shifts": []}, TRUTH)
    assert s["changepoint_found"] is False and s["detected_outages"] == 0
