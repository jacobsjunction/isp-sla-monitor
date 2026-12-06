"""Date-partitioned Parquet lake with idempotent upserts.

Layout::

    <lake>/measurements/measured_date=YYYY-MM-DD/part-0.parquet
    <lake>/_loads.jsonl            # append-only load audit log

Each partition holds at most one row per ``measurement_id``. A load:

* de-duplicates the incoming batch (last ``ingested_at`` wins),
* touches only the partitions its rows fall in (late data rewrites just that day),
* keeps the existing row when an incoming duplicate is identical (no rewrite),
* replaces the existing row when the incoming one differs (a correction),
* writes each changed partition to a temp file then ``os.replace``-s it, so a
  crash never leaves a half-written partition behind.

Re-running the same load is therefore a no-op: zero partitions rewritten.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from isp_sla.schema import ARROW_SCHEMA, COLUMNS, FLOAT_COLUMNS, VALUE_COLUMNS, conform

PARTITION_COL = "measured_date"


@dataclass
class LoadResult:
    rows_in: int = 0
    rows_inserted: int = 0
    rows_updated: int = 0
    rows_unchanged: int = 0
    duplicates_in_batch: int = 0
    partitions_written: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> dict:
        """Compact form for logs: partition count + range instead of the full list."""
        d = self.as_dict()
        parts = d.pop("partitions_written")
        d["partitions_written"] = len(parts)
        if parts:
            d["partition_range"] = [parts[0], parts[-1]]
        return d


def _rows_equal(a: pd.DataFrame, b: pd.DataFrame) -> np.ndarray:
    """Vectorised, null-aware equality of the value columns of two aligned frames."""
    eq = np.ones(len(a), dtype=bool)
    for col in VALUE_COLUMNS:
        x, y = a[col], b[col]
        if col in FLOAT_COLUMNS:
            # values are non-negative, so -1 is a safe NULL sentinel
            same = np.isclose(x.fillna(-1.0), y.fillna(-1.0), rtol=0, atol=1e-9)
        else:
            same = ((x == y) | (x.isna() & y.isna())).to_numpy()
        eq &= same
    return eq


class ParquetLake:
    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root)
        self.table_dir = self.root / "measurements"

    # ------------------------------------------------------------------ paths
    def partition_path(self, day: str) -> Path:
        return self.table_dir / f"{PARTITION_COL}={day}" / "part-0.parquet"

    @property
    def glob(self) -> str:
        return str(self.table_dir / f"{PARTITION_COL}=*" / "*.parquet")

    def partitions(self) -> list[str]:
        if not self.table_dir.exists():
            return []
        return sorted(
            p.name.split("=", 1)[1]
            for p in self.table_dir.iterdir()
            if p.name.startswith(PARTITION_COL)
        )

    # ------------------------------------------------------------------ io
    def _read_partition(self, day: str) -> pd.DataFrame:
        path = self.partition_path(day)
        if not path.exists():
            return conform(pd.DataFrame(columns=COLUMNS))
        return conform(pq.read_table(path, schema=ARROW_SCHEMA).to_pandas())

    def _write_partition(self, day: str, df: pd.DataFrame) -> None:
        path = self.partition_path(day)
        path.parent.mkdir(parents=True, exist_ok=True)
        df = df.sort_values(["measured_at", "measurement_id"]).reset_index(drop=True)
        table = pa.Table.from_pandas(conform(df), schema=ARROW_SCHEMA, preserve_index=False)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        pq.write_table(table, tmp, compression="zstd")
        os.replace(tmp, path)

    def clear(self) -> None:
        """Remove every partition (used only for the fully reproducible synthetic set)."""
        import shutil

        if self.table_dir.exists():
            shutil.rmtree(self.table_dir)

    # ------------------------------------------------------------------ load
    def upsert(self, batch: pd.DataFrame) -> LoadResult:
        result = LoadResult(rows_in=len(batch))
        if batch.empty:
            return result
        batch = conform(batch)
        before = len(batch)
        batch = batch.sort_values("ingested_at").drop_duplicates("measurement_id", keep="last")
        result.duplicates_in_batch = before - len(batch)
        batch[PARTITION_COL] = batch["measured_at"].dt.strftime("%Y-%m-%d")

        for day, incoming in batch.groupby(PARTITION_COL, sort=True):
            incoming = incoming.drop(columns=PARTITION_COL).set_index("measurement_id")
            existing = self._read_partition(day).set_index("measurement_id")
            common = incoming.index.intersection(existing.index)
            new_ids = incoming.index.difference(existing.index)

            changed_ids: pd.Index = pd.Index([])
            if len(common):
                same = _rows_equal(
                    incoming.loc[common].reset_index(), existing.loc[common].reset_index()
                )
                changed_ids = common[~same]
                result.rows_unchanged += int(same.sum())
            result.rows_inserted += len(new_ids)
            result.rows_updated += len(changed_ids)

            if len(new_ids) == 0 and len(changed_ids) == 0:
                continue  # idempotent no-op for this partition
            merged = pd.concat(
                [
                    existing.drop(index=changed_ids),
                    incoming.loc[new_ids.append(changed_ids)],
                ]
            ).reset_index()
            self._write_partition(day, merged)
            result.partitions_written.append(day)

        self._audit(result)
        return result

    def _audit(self, result: LoadResult) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        entry = {"loaded_at": datetime.now(UTC).isoformat(), **result.as_dict()}
        with (self.root / "_loads.jsonl").open("a") as fh:
            fh.write(json.dumps(entry) + "\n")

    # ------------------------------------------------------------------ read
    def read(self) -> pd.DataFrame:
        if not self.partitions():
            return conform(pd.DataFrame(columns=COLUMNS))
        con = duckdb.connect()
        try:
            df = con.execute(
                f"select {', '.join(COLUMNS)} from read_parquet(?, hive_partitioning=true) "
                "order by measured_at",
                [self.glob],
            ).df()
        finally:
            con.close()
        return conform(df)

    def stats(self) -> dict:
        df = self.read()
        return {
            "rows": len(df),
            "partitions": len(self.partitions()),
            "first": df["measured_at"].min().isoformat() if len(df) else None,
            "last": df["measured_at"].max().isoformat() if len(df) else None,
            "failed": int((df["status"] == "failed").sum()) if len(df) else 0,
        }
