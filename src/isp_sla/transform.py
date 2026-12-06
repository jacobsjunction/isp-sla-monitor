"""Run the dbt project against a dataset's lake + warehouse."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path

from isp_sla.config import PROJECT_ROOT, Settings
from isp_sla.storage import ParquetLake

DBT_DIR = PROJECT_ROOT / "dbt"


def dbt_env(settings: Settings, dataset: str) -> dict[str, str]:
    warehouse = settings.warehouse_path(dataset)
    warehouse.parent.mkdir(parents=True, exist_ok=True)
    return {
        "ISP_SLA_DUCKDB_PATH": str(warehouse),
        "ISP_SLA_LAKE_GLOB": ParquetLake(settings.lake_dir(dataset)).glob,
        "DBT_PROFILES_DIR": str(DBT_DIR),
    }


@contextmanager
def _patched_env(extra: dict[str, str]):
    old = {k: os.environ.get(k) for k in extra}
    os.environ.update(extra)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def dbt_args(
    settings: Settings, command: str = "build", target_path: Path | None = None
) -> list[str]:
    args = [
        command,
        "--project-dir", str(DBT_DIR),
        "--profiles-dir", str(DBT_DIR),
        "--vars", json.dumps(settings.dbt_vars()),
    ]  # fmt: skip
    if target_path is not None:
        args += ["--target-path", str(target_path)]
    return args


def run_dbt(settings: Settings, dataset: str, command: str = "build") -> bool:
    """Invoke dbt in-process. Returns True on success."""
    from dbt.cli.main import dbtRunner

    if not ParquetLake(settings.lake_dir(dataset)).partitions():
        raise RuntimeError(f"lake for dataset {dataset!r} is empty; load data first")
    target = settings.dataset_dir(dataset) / "dbt_target"
    with _patched_env(dbt_env(settings, dataset)):
        res = dbtRunner().invoke(dbt_args(settings, command, target_path=target))
    return bool(res.success)
