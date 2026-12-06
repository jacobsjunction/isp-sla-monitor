"""End-to-end: synthetic lake -> dbt build -> analysis -> alerts -> report.

Runs against a temporary data directory; never touches the real DB or lake.
"""

from __future__ import annotations

import duckdb
import pytest

from isp_sla.alerting import AlertEngine, default_rules
from isp_sla.alerting.engine import RuleContext
from isp_sla.analysis import load_analysis, run_analysis, write_analysis
from isp_sla.report.render import build_report
from isp_sla.storage import ParquetLake
from isp_sla.synthetic import SyntheticSpec, generate
from isp_sla.transform import run_dbt

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from isp_sla.config import Settings

    root = tmp_path_factory.mktemp("e2e")
    settings = Settings(data_dir=root / "data")
    df, truth = generate(SyntheticSpec(days=42, interval_minutes=30, outages_per_30_days=4, seed=5))
    ParquetLake(settings.lake_dir("synthetic")).upsert(df)
    assert run_dbt(settings, "synthetic", "build")
    return settings, truth, root, len(df)


def test_marts_reconcile_with_lake(built):
    settings, _, _, n = built
    con = duckdb.connect(str(settings.warehouse_path("synthetic")), read_only=True)
    assert con.execute("select sum(n_tests) from marts.fct_speed_daily").fetchone()[0] == n
    hours = con.execute("select count(distinct hour_of_day) from marts.mart_congestion_profile")
    assert hours.fetchone()[0] == 24
    n_out = con.execute("select count(*) from marts.fct_outage_windows").fetchone()[0]
    assert n_out >= 1
    con.close()


def test_analysis_recovers_planted_changepoint(built):
    settings, truth, _, _ = built
    res = run_analysis(settings, "synthetic")
    write_analysis(settings, "synthetic", res)
    drops = [s for s in res.level_shifts if s["change_pct"] < -20]
    assert drops, "planted degradation not found"
    import pandas as pd

    found = pd.Timestamp(drops[0]["at"]).tz_localize("UTC")
    assert abs((found - pd.Timestamp(truth.changepoint)).days) <= 2
    assert res.sla["download_pass_rate"]["verdict"] == "breach"


def test_alerts_and_report(built):
    settings, _, root, _ = built
    analysis = load_analysis(settings, "synthetic")
    from datetime import UTC, datetime

    alerts = AlertEngine(default_rules(), []).evaluate(
        analysis, RuleContext(settings, "synthetic", datetime.now(UTC))
    )
    assert {"degradation", "sla_breach"} <= {a.rule for a in alerts}
    out = build_report(settings, "synthetic", docs_dir=root / "docs")
    html = out.read_text()
    assert "SYNTHETIC" in html and "ISP report card" in html
    assert (root / "docs" / "img" / "synthetic_daily_bands.png").stat().st_size > 5_000
