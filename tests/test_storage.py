from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from isp_sla.schema import Measurement, make_measurement_id
from isp_sla.storage import ParquetLake


def test_measurement_id_is_deterministic_and_tz_normalised():
    t = datetime(2025, 3, 1, 12, 0, tzinfo=UTC)
    from zoneinfo import ZoneInfo

    same_instant = t.astimezone(ZoneInfo("America/New_York"))
    assert make_measurement_id("a", t) == make_measurement_id("a", same_instant)
    assert make_measurement_id("a", t) != make_measurement_id("b", t)


def test_measurement_rejects_naive_and_negative():
    with pytest.raises(ValueError):
        Measurement(measured_at=datetime(2025, 1, 1), source="x")
    with pytest.raises(ValueError):
        Measurement(measured_at=datetime(2025, 1, 1, tzinfo=UTC), source="x", download_mbps=-1)


def test_upsert_partitions_by_utc_date(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    res = lake.upsert(make_batch(n=4))  # 23:00, 23:30, 00:00, 00:30 -> two days
    assert res.rows_inserted == 4
    assert lake.partitions() == ["2025-01-01", "2025-01-02"]
    assert len(lake.read()) == 4


def test_reload_is_idempotent(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    batch = make_batch(n=6)
    lake.upsert(batch)
    mtimes = {p: lake.partition_path(p).stat().st_mtime_ns for p in lake.partitions()}
    again = lake.upsert(make_batch(n=6, ingested_at=datetime.now(UTC) + timedelta(hours=1)))
    assert again.rows_inserted == 0 and again.rows_updated == 0
    assert again.rows_unchanged == 6
    assert again.partitions_written == []
    assert {p: lake.partition_path(p).stat().st_mtime_ns for p in lake.partitions()} == mtimes


def test_duplicates_in_batch_last_ingested_wins(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    old = make_batch(n=2, ingested_at=datetime(2025, 1, 5, tzinfo=UTC))
    new = make_batch(n=2, down=10.0, ingested_at=datetime(2025, 1, 6, tzinfo=UTC))
    res = lake.upsert(pd.concat([new, old]))
    assert res.duplicates_in_batch == 2
    assert sorted(lake.read()["download_mbps"]) == [10.0, 11.0]


def test_late_correction_rewrites_only_affected_partition(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    lake.upsert(make_batch(n=4))
    untouched = lake.partition_path("2025-01-02").stat().st_mtime_ns
    corrected = make_batch(n=1, down=1.0, ingested_at=datetime.now(UTC) + timedelta(days=1))
    res = lake.upsert(corrected)
    assert res.rows_updated == 1
    assert res.partitions_written == ["2025-01-01"]
    assert lake.partition_path("2025-01-02").stat().st_mtime_ns == untouched
    df = lake.read()
    assert len(df) == 4
    assert df.loc[df["measured_at"] == df["measured_at"].min(), "download_mbps"].item() == 1.0


def test_late_arriving_new_rows_append(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    lake.upsert(make_batch(n=2))
    late = make_batch(n=1, start=datetime(2024, 12, 25, 12, tzinfo=UTC))
    res = lake.upsert(late)
    assert res.rows_inserted == 1
    assert lake.partitions()[0] == "2024-12-25"
    assert lake.stats()["rows"] == 3


def test_failed_measurements_round_trip_nulls(tmp_path):
    lake = ParquetLake(tmp_path)
    from isp_sla.schema import to_frame

    m = Measurement(
        measured_at=datetime(2025, 1, 1, tzinfo=UTC), source="x", status="failed", error="timeout"
    )
    lake.upsert(to_frame([m]))
    assert lake.upsert(to_frame([m])).rows_unchanged == 1
    row = lake.read().iloc[0]
    assert row["status"] == "failed" and pd.isna(row["download_mbps"])


def test_clear_removes_all_partitions(tmp_path, make_batch):
    lake = ParquetLake(tmp_path)
    lake.upsert(make_batch(n=3))
    lake.clear()
    assert lake.partitions() == [] and lake.read().empty
