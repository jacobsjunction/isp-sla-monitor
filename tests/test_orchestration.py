import sqlite3

import dagster as dg
import pytest

from isp_sla.orchestration.definitions import SettingsResource, defs


def test_definitions_load_with_checks_jobs_and_stopped_schedules():
    repo = defs.get_repository_def()
    keys = {k.to_user_string() for k in repo.asset_graph.get_all_asset_keys()}
    for ds in ("real", "synthetic"):
        for name in ("lake_measurements", "dbt_marts", "sla_analysis", "alerts", "report_card"):
            assert f"{ds}/{name}" in keys
    assert "real/live_speedtest" in keys
    assert len(repo.asset_graph.asset_check_keys) == 9
    for sched in repo.schedule_defs:
        assert sched.default_status == dg.DefaultScheduleStatus.STOPPED


def test_live_speedtest_is_not_upstream_of_analysis():
    graph = defs.get_repository_def().asset_graph
    key = dg.AssetKey(["real", "live_speedtest"])
    assert not graph.get(key).child_keys


@pytest.mark.integration
def test_materialise_real_group_against_fake_legacy_db(tmp_path, monkeypatch):
    db = tmp_path / "legacy.db"
    con = sqlite3.connect(db)
    con.execute("create table results (timestamp TEXT, download REAL, upload REAL, ping REAL)")
    con.executemany(
        "insert into results values (?,?,?,?)",
        [(f"2024-10-{d:02d}T12:00:00", 300.0 if d % 5 else 60.0, 280.0, 5.0) for d in range(1, 31)],
    )
    con.commit()
    con.close()
    monkeypatch.setenv("ISP_SLA_LEGACY_DB", str(db))
    monkeypatch.delenv("ISP_SLA_WEBHOOK_URL", raising=False)

    wanted = [
        dg.AssetKey(["real", n])
        for n in ("lake_measurements", "dbt_marts", "sla_analysis", "alerts")
    ]
    selection = dg.AssetSelection.assets(*wanted)
    result = dg.materialize(
        [*defs.assets, *defs.asset_checks],
        selection=selection | selection.checks(),
        resources={"settings": SettingsResource(data_dir=str(tmp_path / "data"))},
    )
    assert result.success
    evals = {e.check_name: e.passed for e in result.get_asset_check_evaluations()}
    assert evals["lake_unique_ids"] and evals["dbt_tests_passed"] and evals["ci_brackets_estimate"]
    assert evals["lake_freshness"] is False  # 2024 data is stale, reported as a WARN check
