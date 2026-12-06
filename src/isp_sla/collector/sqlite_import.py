"""Importer for the legacy ``speedtest_results.db`` sqlite file.

Source table: ``results(timestamp TEXT, download REAL, upload REAL, ping REAL)``
with naive ISO-8601 local timestamps and speeds in Mbit/s. The file is opened
strictly read-only (``mode=ro`` URI) -- the importer can never modify it.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from isp_sla.schema import COLUMNS, STATUS_OK, conform, make_measurement_id

SOURCE = "legacy-sqlite"
BITS_PER_SECOND_THRESHOLD = 100_000  # a median above this cannot be Mbit/s


def read_legacy(path: str | Path, timezone: str = "UTC", table: str = "results") -> pd.DataFrame:
    path = Path(path).resolve()
    if not path.exists():
        raise FileNotFoundError(path)
    if not table.isidentifier():
        raise ValueError("invalid table name")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        raw = pd.read_sql_query(
            f"select timestamp, download, upload, ping from {table}",
            con,  # noqa: S608
        )
    finally:
        con.close()
    return normalise(raw, timezone=timezone)


def normalise(
    raw: pd.DataFrame, timezone: str = "UTC", ingested_at: datetime | None = None
) -> pd.DataFrame:
    """Turn legacy rows into canonical measurements.

    * naive timestamps are localised to ``timezone`` then converted to UTC;
    * unit auto-detection: bits/s columns (median > 1e5) are scaled to Mbit/s;
    * unparseable timestamps / negative values are dropped (and counted).
    """
    df = raw.copy()
    ts = pd.to_datetime(df["timestamp"], errors="coerce", format="ISO8601")
    if ts.dt.tz is None:
        ts = ts.dt.tz_localize(ZoneInfo(timezone), ambiguous="NaT", nonexistent="NaT")
    df["measured_at"] = ts.dt.tz_convert("UTC")
    for col in ("download", "upload"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
        if df[col].median() > BITS_PER_SECOND_THRESHOLD:
            df[col] = df[col] / 1e6
    df["ping"] = pd.to_numeric(df["ping"], errors="coerce")
    valid = df["measured_at"].notna() & (df[["download", "upload", "ping"]].fillna(0) >= 0).all(
        axis=1
    )
    df = df[valid]

    out = pd.DataFrame(
        {
            "measured_at": df["measured_at"],
            "source": SOURCE,
            "status": STATUS_OK,
            "download_mbps": df["download"],
            "upload_mbps": df["upload"],
            "ping_ms": df["ping"],
            "jitter_ms": None,
            "packet_loss_pct": None,
            "error": None,
            "ingested_at": ingested_at or datetime.now(UTC),
        }
    )
    out["measurement_id"] = [
        make_measurement_id(SOURCE, t.to_pydatetime()) for t in out["measured_at"]
    ]
    out.attrs["dropped_rows"] = int((~valid).sum())
    return conform(out[COLUMNS])
