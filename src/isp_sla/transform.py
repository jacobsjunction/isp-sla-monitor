"""Run the dbt project against a dataset's lake + warehouse."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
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
        args += ["--target-path", str(target_path), "--log-path", str(target_path / "logs")]
    return args


def _dbt_executable() -> list[str]:
    exe = Path(sys.executable).parent / "dbt"
    if exe.exists():
        return [str(exe)]
    found = shutil.which("dbt")
    if found:
        return [found]
    return [sys.executable, "-c", "from dbt.cli.main import cli; cli()"]


def run_dbt(settings: Settings, dataset: str, command: str = "build", quiet: bool = False) -> bool:
    """Invoke dbt in a subprocess. Returns True on success.

    A subprocess (rather than ``dbtRunner`` in-process) keeps dbt's global state
    and its cached DuckDB connection out of the caller -- otherwise a later
    read-only connection to the same warehouse file in this process fails.
    """
    if not ParquetLake(settings.lake_dir(dataset)).partitions():
        raise RuntimeError(f"lake for dataset {dataset!r} is empty; load data first")
    target = settings.dataset_dir(dataset) / "dbt_target"
    env = {**os.environ, **dbt_env(settings, dataset)}
    cmd = [*_dbt_executable(), *dbt_args(settings, command, target_path=target)]
    if quiet:
        cmd.insert(len(_dbt_executable()), "--quiet")
    proc = subprocess.run(cmd, env=env, cwd=DBT_DIR, check=False)
    return proc.returncode == 0
