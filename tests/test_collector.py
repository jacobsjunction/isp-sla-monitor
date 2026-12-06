from __future__ import annotations

import sqlite3
import sys
import types
from datetime import UTC, datetime

import pytest

from isp_sla.collector import get_backend, run_collection
from isp_sla.collector.base import sanitise_error
from isp_sla.collector.ookla import from_json
from isp_sla.collector.speedtest_cli import from_result_dict
from isp_sla.collector.sqlite_import import read_legacy
from isp_sla.storage import ParquetLake

OOKLA_PAYLOAD = {
    "type": "result",
    "timestamp": "2025-02-01T10:00:00Z",
    "ping": {"jitter": 0.8, "latency": 6.2},
    "download": {"bandwidth": 37_500_000},  # bytes/s -> 300 Mbit/s
    "upload": {"bandwidth": 12_500_000},
    "packetLoss": 0.0,
    "isp": "Should Be Dropped",
    "interface": {"externalIp": "203.0.113.7"},
    "server": {"id": 1234, "location": "Somewhere"},
}


def test_ookla_json_mapping_converts_bytes_and_drops_pii():
    m = from_json(OOKLA_PAYLOAD)
    assert m.download_mbps == pytest.approx(300.0)
    assert m.upload_mbps == pytest.approx(100.0)
    assert m.jitter_ms == 0.8
    assert not any("203.0.113" in str(v) for v in vars(m).values())


def test_speedtest_cli_mapping_converts_bits():
    m = from_result_dict(
        {
            "download": 2.5e8,
            "upload": 5e7,
            "ping": 7.1,
            "timestamp": "2025-02-01T10:00:00.1Z",
            "client": {"ip": "198.51.100.1", "isp": "x"},
            "server": {"id": "99"},
        }
    )
    assert (m.download_mbps, m.upload_mbps, m.ping_ms) == (250.0, 50.0, 7.1)
    assert m.measured_at.tzinfo is not None


def test_sanitise_error_strips_ips_and_urls():
    msg = sanitise_error(RuntimeError("connect to 192.0.2.10 via http://srv.example:8080/x failed"))
    assert "192.0.2.10" not in msg and "srv.example" not in msg
    assert msg.startswith("RuntimeError")


def test_speedtest_backend_failure_is_recorded_not_raised(monkeypatch, tmp_path):
    fake = types.ModuleType("speedtest")

    class Boom:
        def __init__(self, **kw):
            raise OSError("network unreachable 10.0.0.1")

    fake.Speedtest = Boom
    monkeypatch.setitem(sys.modules, "speedtest", fake)
    m, res = run_collection(get_backend("speedtest-cli"), ParquetLake(tmp_path))
    assert m.status == "failed" and "<ip>" in m.error
    assert res.rows_inserted == 1


def test_speedtest_backend_success_with_fake_module(monkeypatch, tmp_path):
    fake = types.ModuleType("speedtest")

    class Fake:
        def __init__(self, **kw):
            self.results = types.SimpleNamespace(
                dict=lambda: {"download": 3e8, "upload": 1e8, "ping": 5.0, "timestamp": None}
            )

        def get_best_server(self):
            pass

        def download(self, **kw):
            pass

        def upload(self, **kw):
            pass

    fake.Speedtest = Fake
    monkeypatch.setitem(sys.modules, "speedtest", fake)
    m = get_backend("speedtest-cli").measure()
    assert m.status == "ok" and m.download_mbps == 300.0


def test_unknown_backend():
    with pytest.raises(ValueError, match="available"):
        get_backend("carrier-pigeon")


def test_ookla_backend_missing_binary_is_failure():
    m = get_backend("ookla-cli", binary="definitely-not-a-real-binary").measure()
    assert m.status == "failed"


@pytest.fixture
def legacy_db(tmp_path):
    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.execute("create table results (timestamp TEXT, download REAL, upload REAL, ping REAL)")
    con.executemany(
        "insert into results values (?,?,?,?)",
        [
            ("2024-09-02T12:00:00.123456", 301.5, 280.0, 5.1),
            ("2024-09-03T12:00:00", 290.0, 270.0, 5.0),
            ("not-a-date", 1.0, 1.0, 1.0),
            ("2024-09-04T12:00:00", -5.0, 1.0, 1.0),
        ],
    )
    con.commit()
    con.close()
    return path


def test_legacy_import_is_read_only_and_idempotent(legacy_db, tmp_path):
    before = legacy_db.read_bytes()
    df = read_legacy(legacy_db, timezone="Europe/Berlin")
    assert len(df) == 2 and df.attrs["dropped_rows"] == 2
    # 12:00 CEST == 10:00 UTC
    assert df["measured_at"].iloc[0] == datetime(2024, 9, 2, 10, 0, 0, 123456, tzinfo=UTC)
    lake = ParquetLake(tmp_path / "lake")
    assert lake.upsert(df).rows_inserted == 2
    assert lake.upsert(read_legacy(legacy_db, timezone="Europe/Berlin")).rows_unchanged == 2
    assert legacy_db.read_bytes() == before


def test_legacy_import_detects_bits_per_second(tmp_path):
    path = tmp_path / "bps.db"
    con = sqlite3.connect(path)
    con.execute("create table results (timestamp TEXT, download REAL, upload REAL, ping REAL)")
    con.execute("insert into results values ('2024-01-01T00:00:00', 250000000, 50000000, 4)")
    con.commit()
    con.close()
    df = read_legacy(path)
    assert df["download_mbps"].item() == 250.0
