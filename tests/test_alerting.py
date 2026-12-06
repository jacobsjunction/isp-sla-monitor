import io
import json
from datetime import UTC, datetime, timedelta

import pytest

from isp_sla.alerting import AlertEngine, JsonlFileSink, StdoutSink, WebhookSink, default_rules
from isp_sla.alerting.engine import (
    Alert,
    RuleContext,
    degradation_rule,
    outage_rule,
    sla_breach_rule,
)
from isp_sla.config import Settings

NOW = datetime(2025, 3, 1, tzinfo=UTC)


@pytest.fixture
def ctx():
    return RuleContext(Settings(), "synthetic", NOW)


def analysis(**kw):
    base = {
        "first_test": "2025-01-01T00:00:00+00:00",
        "last_test": "2025-03-01T00:00:00+00:00",
        "outages": [],
        "level_shifts": [],
        "cusum_alarms": [],
        "sla": {},
        "statements": {},
    }
    return {**base, **kw}


def test_outage_rule_thresholds(ctx):
    a = analysis(outages=[
        {"started_at": "2025-02-01T10:00:00+00:00", "ended_at": "2025-02-01T10:10:00+00:00",
         "duration_minutes": 10, "n_down_tests": 1, "ongoing": False},
        {"started_at": "2025-02-01T20:00:00+00:00", "ended_at": "2025-02-01T21:00:00+00:00",
         "duration_minutes": 60, "n_down_tests": 1, "ongoing": False},
        {"started_at": "2025-02-02T10:00:00+00:00", "ended_at": "2025-02-02T12:00:00+00:00",
         "duration_minutes": 120, "n_down_tests": 4, "ongoing": False},
        {"started_at": "2025-03-01T00:00:00+00:00", "ended_at": "2025-03-01T00:00:00+00:00",
         "duration_minutes": 0, "n_down_tests": 1, "ongoing": True},
    ])  # fmt: skip
    alerts = outage_rule(a, ctx)
    assert [x.severity for x in alerts] == ["warning", "critical"]


def test_degradation_rule_severity_depends_on_sla_floor(ctx):
    a = analysis(level_shifts=[
        {"at": "2025-02-01T00:00:00", "before_median": 300, "after_median": 255, "change_pct": -15},
        {"at": "2025-02-10T00:00:00", "before_median": 255, "after_median": 150, "change_pct": -41},
        {"at": "2025-02-20T00:00:00", "before_median": 150, "after_median": 290, "change_pct": 93},
    ], cusum_alarms=[{"at": "2025-02-02", "direction": "down", "statistic": 6}])  # fmt: skip
    alerts = degradation_rule(a, ctx)
    assert [x.severity for x in alerts] == ["warning", "critical", "info"]


def test_sla_rule(ctx):
    est = {"target": 0.9, "estimate": 0.6, "ci_low": 0.5, "ci_high": 0.7, "verdict": "breach"}
    ok = {"target": 0.9, "estimate": 0.95, "ci_low": 0.91, "ci_high": 0.98, "verdict": "compliant"}
    alerts = sla_breach_rule(analysis(sla={"download_pass_rate": est, "upload_pass_rate": ok}), ctx)
    assert len(alerts) == 1 and alerts[0].severity == "critical"


def test_lookback_filters_old_events():
    ctx = RuleContext(Settings(), "real", NOW, lookback=timedelta(days=7))
    a = analysis(
        outages=[
            {
                "started_at": "2025-01-01T00:00:00+00:00",
                "ended_at": "x",
                "duration_minutes": 600,
                "n_down_tests": 9,
                "ongoing": False,
            }
        ]
    )
    assert outage_rule(a, ctx) == []


def test_engine_dedupes_across_runs(tmp_path, ctx):
    buf = io.StringIO()
    jsonl = tmp_path / "alerts.jsonl"
    engine = AlertEngine(
        default_rules(), [StdoutSink(buf), JsonlFileSink(jsonl)], tmp_path / "state.json"
    )
    a = analysis(
        level_shifts=[
            {
                "at": "2025-02-10T00:00:00",
                "before_median": 300,
                "after_median": 150,
                "change_pct": -50,
            }
        ]
    )
    assert len(engine.run(a, ctx)) == 1
    assert engine.run(a, ctx) == []  # already sent
    assert len(engine.run(a, ctx, resend=True)) == 1
    assert "[CRIT]" in buf.getvalue()
    assert len(jsonl.read_text().splitlines()) == 2


def test_alert_validates_severity():
    with pytest.raises(ValueError):
        Alert("r", "apocalyptic", "t", "d", "f", "real")


class _Resp:
    def __init__(self, status):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_webhook_posts_json_without_network():
    captured = {}

    def fake_open(req, timeout):
        captured["url"], captured["body"] = req.full_url, json.loads(req.data)
        captured["method"] = req.get_method()
        return _Resp(204)

    sink = WebhookSink("https://hooks.example.invalid/abc", opener=fake_open)
    sink.send([Alert("outage", "critical", "Down", "detail", "fp", "real")])
    assert captured["method"] == "POST"
    assert captured["body"]["alerts"][0]["rule"] == "outage"
    assert "Down" in captured["body"]["text"]


def test_webhook_error_status_raises():
    sink = WebhookSink("https://hooks.example.invalid/abc", opener=lambda r, timeout: _Resp(500))
    with pytest.raises(RuntimeError):
        sink.send([Alert("x", "info", "t", "d", "f", "real")])


def test_webhook_from_env(monkeypatch):
    monkeypatch.delenv("ISP_SLA_WEBHOOK_URL", raising=False)
    assert WebhookSink.from_env("ISP_SLA_WEBHOOK_URL") is None
    monkeypatch.setenv("ISP_SLA_WEBHOOK_URL", "https://hooks.example.invalid/x")
    assert isinstance(WebhookSink.from_env("ISP_SLA_WEBHOOK_URL"), WebhookSink)
    with pytest.raises(ValueError):
        WebhookSink("file:///etc/passwd")
