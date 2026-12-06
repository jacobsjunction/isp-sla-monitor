"""Typed configuration loaded from YAML.

Resolution order for the config file:
1. explicit path passed to :func:`load_settings`
2. ``ISP_SLA_CONFIG`` environment variable
3. ``config/settings.yaml`` relative to the project root
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "settings.yaml"
DATASETS = ("real", "synthetic")


@dataclass(frozen=True)
class Plan:
    name: str = "Fibre 300"
    download_mbps: float = 300.0
    upload_mbps: float = 300.0
    compliance_fraction: float = 0.8
    target_pass_rate: float = 0.9

    @property
    def download_threshold_mbps(self) -> float:
        return self.download_mbps * self.compliance_fraction

    @property
    def upload_threshold_mbps(self) -> float:
        return self.upload_mbps * self.compliance_fraction

    def __post_init__(self) -> None:
        if self.download_mbps <= 0 or self.upload_mbps <= 0:
            raise ValueError("advertised speeds must be positive")
        for name in ("compliance_fraction", "target_pass_rate"):
            v = getattr(self, name)
            if not 0 < v <= 1:
                raise ValueError(f"{name} must be in (0, 1], got {v}")


@dataclass(frozen=True)
class OutageConfig:
    failed_download_mbps: float = 1.0
    max_gap_minutes: int = 90


@dataclass(frozen=True)
class AnalyticsConfig:
    bootstrap_resamples: int = 2000
    confidence: float = 0.95
    changepoint_min_segment_days: int = 7
    anomaly_z_threshold: float = 3.5


@dataclass(frozen=True)
class AlertingConfig:
    degradation_min_drop_pct: float = 15.0
    outage_min_minutes: int = 30
    outage_min_tests: int = 2  # one failed test is weak evidence; require corroboration
    webhook_url_env: str = "ISP_SLA_WEBHOOK_URL"


@dataclass(frozen=True)
class Settings:
    isp_name: str = "Example ISP"
    plan: Plan = field(default_factory=Plan)
    timezone: str = "UTC"
    data_dir: Path = PROJECT_ROOT / "data"
    outage: OutageConfig = field(default_factory=OutageConfig)
    analytics: AnalyticsConfig = field(default_factory=AnalyticsConfig)
    alerting: AlertingConfig = field(default_factory=AlertingConfig)

    # ---- dataset-scoped paths -------------------------------------------------
    def dataset_dir(self, dataset: str) -> Path:
        if dataset not in DATASETS:
            raise ValueError(f"unknown dataset {dataset!r}; expected one of {DATASETS}")
        return self.data_dir / dataset

    def lake_dir(self, dataset: str) -> Path:
        return self.dataset_dir(dataset) / "lake"

    def warehouse_path(self, dataset: str) -> Path:
        return self.dataset_dir(dataset) / "warehouse.duckdb"

    def alerts_dir(self, dataset: str) -> Path:
        return self.dataset_dir(dataset) / "alerts"

    def dbt_vars(self) -> dict[str, Any]:
        """Plan + thresholds handed to dbt as ``--vars``."""
        return {
            "advertised_down_mbps": self.plan.download_mbps,
            "advertised_up_mbps": self.plan.upload_mbps,
            "compliance_fraction": self.plan.compliance_fraction,
            "target_pass_rate": self.plan.target_pass_rate,
            "outage_mbps": self.outage.failed_download_mbps,
            "outage_max_gap_minutes": self.outage.max_gap_minutes,
            "timezone": self.timezone,
        }


def _section(cls: type, raw: dict[str, Any] | None):
    raw = raw or {}
    known = {f for f in cls.__dataclass_fields__}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"unknown keys for {cls.__name__}: {sorted(unknown)}")
    return cls(**raw)


def load_settings(path: str | os.PathLike[str] | None = None, **overrides: Any) -> Settings:
    cfg_path = Path(path or os.environ.get("ISP_SLA_CONFIG") or DEFAULT_CONFIG)
    raw: dict[str, Any] = {}
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text()) or {}
    data_dir = Path(os.environ.get("ISP_SLA_DATA_DIR") or raw.get("data_dir", "data"))
    if not data_dir.is_absolute():
        data_dir = PROJECT_ROOT / data_dir
    settings = Settings(
        isp_name=raw.get("isp_name", "Example ISP"),
        plan=_section(Plan, raw.get("plan")),
        timezone=raw.get("timezone", "UTC"),
        data_dir=data_dir,
        outage=_section(OutageConfig, raw.get("outage")),
        analytics=_section(AnalyticsConfig, raw.get("analytics")),
        alerting=_section(AlertingConfig, raw.get("alerting")),
    )
    if overrides:
        from dataclasses import replace

        settings = replace(settings, **overrides)
    return settings
