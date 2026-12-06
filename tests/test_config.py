from pathlib import Path

import pytest

from isp_sla.config import Plan, load_settings


def test_repo_config_loads_and_is_generic():
    s = load_settings()
    assert s.plan.download_mbps > 0
    assert s.plan.download_threshold_mbps == pytest.approx(
        s.plan.download_mbps * s.plan.compliance_fraction
    )
    assert s.isp_name == "Example ISP"  # the committed config must stay non-identifying


def test_unknown_keys_rejected(tmp_path: Path):
    p = tmp_path / "c.yaml"
    p.write_text("plan:\n  download_mbps: 100\n  typo_key: 1\n")
    with pytest.raises(ValueError, match="typo_key"):
        load_settings(p)


def test_plan_validation():
    with pytest.raises(ValueError):
        Plan(compliance_fraction=1.5)
    with pytest.raises(ValueError):
        Plan(download_mbps=0)


def test_dataset_paths_are_isolated(tmp_path):
    s = load_settings(data_dir=tmp_path)
    assert s.lake_dir("real") != s.lake_dir("synthetic")
    with pytest.raises(ValueError):
        s.lake_dir("prod")


def test_dbt_vars_reflect_plan(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("plan:\n  download_mbps: 500\n  upload_mbps: 50\n")
    v = load_settings(p).dbt_vars()
    assert v["advertised_down_mbps"] == 500 and v["advertised_up_mbps"] == 50
