"""Backend built on the open-source ``speedtest-cli`` package (Ookla servers).

Only throughput and latency leave this module. The library's result dict also
carries the client's public IP, ISP name, coordinates and the chosen server's
ID/host/location -- all of which are deliberately discarded.
"""

from __future__ import annotations

from datetime import UTC, datetime

from isp_sla.collector.base import failed, register_backend
from isp_sla.schema import Measurement

SOURCE = "speedtest-cli"


def from_result_dict(result: dict, measured_at: datetime | None = None) -> Measurement:
    """Map ``speedtest.Speedtest().results.dict()`` onto the canonical schema."""
    ts = result.get("timestamp")
    if measured_at is None and ts:
        measured_at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return Measurement(
        measured_at=(measured_at or datetime.now(UTC)).astimezone(UTC),
        source=SOURCE,
        download_mbps=round(float(result["download"]) / 1e6, 3),  # bits/s -> Mbit/s
        upload_mbps=round(float(result["upload"]) / 1e6, 3),
        ping_ms=round(float(result["ping"]), 3),
    )


@register_backend(SOURCE)
class SpeedtestCliBackend:
    name = SOURCE

    def __init__(self, timeout: int = 30, secure: bool = True, threads: int | None = None):
        self.timeout = timeout
        self.secure = secure
        self.threads = threads

    def measure(self) -> Measurement:
        started = datetime.now(UTC)
        try:
            import speedtest  # lazy: keeps import cheap for tests/CI

            st = speedtest.Speedtest(timeout=self.timeout, secure=self.secure)
            st.get_best_server()
            st.download(threads=self.threads)
            st.upload(threads=self.threads, pre_allocate=False)
            return from_result_dict(st.results.dict(), measured_at=started)
        except Exception as exc:  # any failure is an observation, not a crash
            return failed(SOURCE, exc, at=started)
