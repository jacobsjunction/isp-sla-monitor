"""Alert rules and the engine that evaluates, de-duplicates and dispatches them.

Rules are small pure functions ``(analysis: dict, ctx: RuleContext) -> list[Alert]``
operating on the JSON written by :mod:`isp_sla.analysis`, so they are trivial
to unit-test and new rules need no plumbing.

Each alert has a stable ``fingerprint``; the engine remembers fingerprints it
has already sent (``state.json``) so a scheduled run does not re-page for the
same outage every time it fires.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from isp_sla.config import Settings

SEVERITIES = ("info", "warning", "critical")


@dataclass(frozen=True)
class Alert:
    rule: str
    severity: str
    title: str
    detail: str
    fingerprint: str
    dataset: str
    context: dict[str, Any] = field(default_factory=dict)
    raised_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ValueError(f"bad severity {self.severity!r}")

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RuleContext:
    settings: Settings
    dataset: str
    now: datetime
    lookback: timedelta | None = None  # only alert on events newer than now - lookback

    def recent(self, iso_ts: str) -> bool:
        if self.lookback is None:
            return True
        ts = datetime.fromisoformat(iso_ts)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        return ts >= self.now - self.lookback


Rule = Callable[[dict, RuleContext], list[Alert]]


# --------------------------------------------------------------------------- rules
def outage_rule(analysis: dict, ctx: RuleContext) -> list[Alert]:
    out = []
    min_minutes = ctx.settings.alerting.outage_min_minutes
    min_tests = ctx.settings.alerting.outage_min_tests
    for o in analysis.get("outages", []):
        if not ctx.recent(o["started_at"]):
            continue
        if o["ongoing"]:
            sev, title = "critical", "Connection down (ongoing)"
        elif o["duration_minutes"] >= min_minutes and o["n_down_tests"] >= min_tests:
            sev, title = "warning", f"Outage of {o['duration_minutes']:.0f} min"
        else:
            continue
        out.append(
            Alert(
                "outage", sev, title,
                f"{o['n_down_tests']} consecutive failed/near-zero tests from {o['started_at']} "
                f"to {o['ended_at']}.",
                f"outage:{o['started_at']}", ctx.dataset, o,
            )
        )  # fmt: skip
    return out


def degradation_rule(analysis: dict, ctx: RuleContext) -> list[Alert]:
    out = []
    plan = ctx.settings.plan
    min_drop = ctx.settings.alerting.degradation_min_drop_pct
    for s in analysis.get("level_shifts", []):
        if s["change_pct"] > -min_drop or not ctx.recent(s["at"]):
            continue
        below = s["after_median"] < plan.download_threshold_mbps
        floor = f" (below the {plan.download_threshold_mbps:.0f} Mbit/s SLA floor)" if below else ""
        out.append(
            Alert(
                "degradation",
                "critical" if below else "warning",
                f"Download median fell {abs(s['change_pct']):.0f}%",
                f"Changepoint at {s['at'][:10]}: daily median {s['before_median']:.0f} -> "
                f"{s['after_median']:.0f} Mbit/s{floor}.",
                f"degradation:{s['at'][:10]}", ctx.dataset, s,
            )
        )  # fmt: skip
    for a in analysis.get("cusum_alarms", []):
        if a["direction"] == "down" and ctx.recent(a["at"]):
            out.append(
                Alert(
                    "cusum", "info", "Early warning: sustained downward drift",
                    f"CUSUM statistic {a['statistic']} crossed the threshold on {a['at'][:10]}.",
                    f"cusum:{a['at'][:10]}", ctx.dataset, a,
                )
            )  # fmt: skip
    return out


def sla_breach_rule(analysis: dict, ctx: RuleContext) -> list[Alert]:
    out = []
    period = f"{(analysis.get('first_test') or '')[:10]}..{(analysis.get('last_test') or '')[:10]}"
    for metric, est in analysis.get("sla", {}).items():
        if est.get("target") is None:
            continue
        stmt = analysis.get("statements", {}).get(metric, "")
        if est["verdict"] == "breach":
            sev = "critical"
        elif est["verdict"] == "inconclusive" and est["estimate"] < est["target"]:
            sev = "info"
        else:
            continue
        out.append(
            Alert(
                "sla_breach", sev,
                f"SLA {'breach' if sev == 'critical' else 'at risk'}: {metric.replace('_', ' ')}",
                stmt, f"sla:{metric}:{period}:{est['verdict']}", ctx.dataset, est,
            )
        )  # fmt: skip
    return out


def default_rules() -> list[Rule]:
    return [outage_rule, degradation_rule, sla_breach_rule]


# --------------------------------------------------------------------------- engine
class Sink(Protocol):
    def send(self, alerts: list[Alert]) -> None: ...


class AlertEngine:
    def __init__(
        self, rules: Iterable[Rule], sinks: Iterable[Sink], state_path: Path | None = None
    ):
        self.rules = list(rules)
        self.sinks = list(sinks)
        self.state_path = state_path

    def _load_state(self) -> set[str]:
        if self.state_path and self.state_path.exists():
            return set(json.loads(self.state_path.read_text()).get("sent", []))
        return set()

    def _save_state(self, sent: set[str]) -> None:
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({"sent": sorted(sent)}, indent=2))

    def evaluate(self, analysis: dict, ctx: RuleContext) -> list[Alert]:
        alerts: list[Alert] = []
        for rule in self.rules:
            alerts.extend(rule(analysis, ctx))
        order = {s: i for i, s in enumerate(SEVERITIES)}
        return sorted(alerts, key=lambda a: (-order[a.severity], a.fingerprint))

    def run(self, analysis: dict, ctx: RuleContext, resend: bool = False) -> list[Alert]:
        """Evaluate rules, drop already-sent fingerprints, dispatch, persist state."""
        sent = set() if resend else self._load_state()
        new = [a for a in self.evaluate(analysis, ctx) if a.fingerprint not in sent]
        if new:
            for sink in self.sinks:
                sink.send(new)
        self._save_state(sent | {a.fingerprint for a in new})
        return new
