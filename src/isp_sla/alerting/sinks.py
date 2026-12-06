"""Alert sinks: stdout, JSON-lines file and an optional generic webhook.

The webhook URL is read from an environment variable named in config
(``ISP_SLA_WEBHOOK_URL`` by default) -- never from a committed file. With no URL
configured the webhook sink is simply not created.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import TextIO

from isp_sla.alerting.engine import Alert

ICON = {"critical": "[CRIT]", "warning": "[WARN]", "info": "[INFO]"}


class StdoutSink:
    def __init__(self, stream: TextIO | None = None):
        self.stream = stream or sys.stdout

    def send(self, alerts: list[Alert]) -> None:
        for a in alerts:
            print(
                f"{ICON[a.severity]} {a.dataset}/{a.rule}: {a.title} -- {a.detail}",
                file=self.stream,
            )


class JsonlFileSink:
    def __init__(self, path: Path):
        self.path = Path(path)

    def send(self, alerts: list[Alert]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            for a in alerts:
                fh.write(json.dumps(a.as_dict(), default=str) + "\n")


class WebhookSink:
    """POST a JSON body ``{"text": ..., "alerts": [...]}``.

    ``text`` makes it drop-in compatible with Slack/Mattermost/Discord-style
    incoming webhooks; ``alerts`` carries the structured payload.
    """

    def __init__(self, url: str, timeout: float = 10.0, opener=urllib.request.urlopen):
        if not url.startswith(("https://", "http://")):
            raise ValueError("webhook url must be http(s)")
        self.url = url
        self.timeout = timeout
        self._open = opener

    @classmethod
    def from_env(cls, var: str) -> WebhookSink | None:
        url = os.environ.get(var, "").strip()
        return cls(url) if url else None

    def payload(self, alerts: list[Alert]) -> bytes:
        text = "\n".join(f"{ICON[a.severity]} {a.title}: {a.detail}" for a in alerts)
        return json.dumps({"text": text, "alerts": [a.as_dict() for a in alerts]}).encode()

    def send(self, alerts: list[Alert]) -> None:
        req = urllib.request.Request(
            self.url, data=self.payload(alerts), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "isp-sla-monitor"},
        )  # fmt: skip
        with self._open(req, timeout=self.timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"webhook returned HTTP {resp.status}")
