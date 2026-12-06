"""Backend for Ookla's official ``speedtest`` binary (``--format=json``).

The binary is not bundled; this backend is used when it is on ``PATH``. Its JSON
reports bandwidth in *bytes* per second, and also includes interface IPs, ISP
name and server details, which are dropped here.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime

from isp_sla.collector.base import failed, register_backend
from isp_sla.schema import Measurement

SOURCE = "ookla-cli"


def from_json(payload: dict) -> Measurement:
    if payload.get("type") != "result":
        raise ValueError(f"unexpected payload type {payload.get('type')!r}")
    ping = payload.get("ping") or {}
    return Measurement(
        measured_at=datetime.fromisoformat(payload["timestamp"].replace("Z", "+00:00")),
        source=SOURCE,
        download_mbps=round(payload["download"]["bandwidth"] * 8 / 1e6, 3),
        upload_mbps=round(payload["upload"]["bandwidth"] * 8 / 1e6, 3),
        ping_ms=ping.get("latency"),
        jitter_ms=ping.get("jitter"),
        packet_loss_pct=payload.get("packetLoss"),
    )


@register_backend(SOURCE)
class OoklaCliBackend:
    name = SOURCE

    def __init__(self, binary: str = "speedtest", timeout: int = 120):
        self.binary = binary
        self.timeout = timeout

    def measure(self) -> Measurement:
        started = datetime.now(UTC)
        exe = shutil.which(self.binary)
        if exe is None:
            return failed(SOURCE, f"binary {self.binary!r} not found on PATH", at=started)
        try:
            proc = subprocess.run(
                [exe, "--format=json", "--accept-license", "--accept-gdpr"],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=True,
            )
            return from_json(json.loads(proc.stdout))
        except Exception as exc:
            return failed(SOURCE, exc, at=started)
