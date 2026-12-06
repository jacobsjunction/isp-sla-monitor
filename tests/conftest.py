from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from isp_sla.config import Settings
from isp_sla.schema import Measurement, to_frame


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def make_batch():
    def _make(
        n=5,
        start=datetime(2025, 1, 1, 23, 0, tzinfo=UTC),
        step_min=30,
        down=250.0,
        source="test",
        ingested_at=None,
    ):
        ms = [
            Measurement(
                measured_at=start + timedelta(minutes=step_min * i),
                source=source,
                download_mbps=down + i,
                upload_mbps=100.0,
                ping_ms=5.0,
            )
            for i in range(n)
        ]
        return to_frame(ms, ingested_at=ingested_at)

    return _make
