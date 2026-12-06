"""Canonical measurement schema shared by every collector and the lake.

Deliberately excludes anything that could identify the household: no public IP,
no ISP account, no test-server ID or server coordinates. Collectors must map
their native payloads onto these columns and drop everything else.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import pandas as pd
import pyarrow as pa

STATUS_OK = "ok"
STATUS_FAILED = "failed"

ARROW_SCHEMA = pa.schema(
    [
        pa.field("measurement_id", pa.string(), nullable=False),
        pa.field("measured_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source", pa.string(), nullable=False),
        pa.field("status", pa.string(), nullable=False),
        pa.field("download_mbps", pa.float64()),
        pa.field("upload_mbps", pa.float64()),
        pa.field("ping_ms", pa.float64()),
        pa.field("jitter_ms", pa.float64()),
        pa.field("packet_loss_pct", pa.float64()),
        pa.field("error", pa.string()),
        pa.field("ingested_at", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)
COLUMNS = [f.name for f in ARROW_SCHEMA]
VALUE_COLUMNS = [c for c in COLUMNS if c not in ("measurement_id", "ingested_at")]
FLOAT_COLUMNS = ["download_mbps", "upload_mbps", "ping_ms", "jitter_ms", "packet_loss_pct"]


def make_measurement_id(source: str, measured_at: datetime) -> str:
    """Deterministic natural key: one measurement per source per instant.

    Re-importing the same source row always yields the same id, which is what
    makes loads idempotent.
    """
    if measured_at.tzinfo is None:
        raise ValueError("measured_at must be timezone-aware")
    ts = measured_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")
    return hashlib.sha256(f"{source}|{ts}".encode()).hexdigest()[:20]


@dataclass(frozen=True)
class Measurement:
    measured_at: datetime
    source: str
    status: str = STATUS_OK
    download_mbps: float | None = None
    upload_mbps: float | None = None
    ping_ms: float | None = None
    jitter_ms: float | None = None
    packet_loss_pct: float | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.measured_at.tzinfo is None:
            raise ValueError("measured_at must be timezone-aware")
        if self.status not in (STATUS_OK, STATUS_FAILED):
            raise ValueError(f"invalid status {self.status!r}")
        for name in FLOAT_COLUMNS:
            v = getattr(self, name)
            if v is not None and v < 0:
                raise ValueError(f"{name} must be non-negative, got {v}")

    @property
    def measurement_id(self) -> str:
        return make_measurement_id(self.source, self.measured_at)


def to_frame(
    measurements: Iterable[Measurement], ingested_at: datetime | None = None
) -> pd.DataFrame:
    ingested_at = ingested_at or datetime.now(UTC)
    rows = []
    for m in measurements:
        d = asdict(m)
        d["measurement_id"] = m.measurement_id
        d["ingested_at"] = ingested_at
        rows.append(d)
    return conform(pd.DataFrame(rows, columns=COLUMNS))


def conform(df: pd.DataFrame) -> pd.DataFrame:
    """Coerce a frame to the canonical column order and dtypes."""
    missing = set(COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"frame missing columns: {sorted(missing)}")
    out = df[COLUMNS].copy()
    for col in ("measured_at", "ingested_at"):
        out[col] = pd.to_datetime(out[col], utc=True).astype("datetime64[us, UTC]")
    for col in FLOAT_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    for col in ("measurement_id", "source", "status", "error"):
        out[col] = out[col].astype("object").where(out[col].notna(), None)
    return out.reset_index(drop=True)
