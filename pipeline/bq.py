"""Thin BigQuery helpers: SQL templating, query/load wrappers, Arrow <-> table schema."""
from __future__ import annotations

import io
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from google.cloud import bigquery

from .config import Config

_TOKEN = re.compile(r"\{(project|raw|staging|curated|ops)\}")

_ARROW_TYPES = {
    "STRING": pa.string(), "INT64": pa.int64(), "INTEGER": pa.int64(),
    "FLOAT64": pa.float64(), "FLOAT": pa.float64(), "BOOL": pa.bool_(), "BOOLEAN": pa.bool_(),
    "DATE": pa.date32(), "TIMESTAMP": pa.timestamp("us", tz="UTC"),
}


def client(cfg: Config) -> bigquery.Client:
    return bigquery.Client(project=cfg.project, location=cfg.location)


def render(sql: str, cfg: Config) -> str:
    """Replace {raw}/{staging}/{curated}/{ops}/{project} tokens (and only those)."""
    tokens = cfg.tokens()
    return _TOKEN.sub(lambda m: tokens[m.group(1)], sql)


def _param(name: str, value: Any) -> bigquery.ScalarQueryParameter:
    if isinstance(value, bool):
        return bigquery.ScalarQueryParameter(name, "BOOL", value)
    if isinstance(value, datetime):
        return bigquery.ScalarQueryParameter(name, "TIMESTAMP", value)
    if isinstance(value, date):
        return bigquery.ScalarQueryParameter(name, "DATE", value)
    if isinstance(value, int):
        return bigquery.ScalarQueryParameter(name, "INT64", value)
    if isinstance(value, float):
        return bigquery.ScalarQueryParameter(name, "FLOAT64", value)
    return bigquery.ScalarQueryParameter(name, "STRING", str(value))


def run_sql(cfg: Config, sql: str, params: dict[str, Any] | None = None):
    """Run (possibly multi-statement) SQL; only passes parameters the SQL actually uses."""
    sql = render(sql, cfg)
    used = [(k, v) for k, v in (params or {}).items() if f"@{k}" in sql]
    job_config = bigquery.QueryJobConfig(query_parameters=[_param(k, v) for k, v in used])
    return client(cfg).query(sql, job_config=job_config).result()


def run_sql_file(cfg: Config, relpath: str, params: dict[str, Any] | None = None):
    return run_sql(cfg, (cfg.sql_dir / relpath).read_text(), params)


def scalar(cfg: Config, sql: str, params: dict[str, Any] | None = None):
    rows = list(run_sql(cfg, sql, params))
    return rows[0][0] if rows else None


def query_df(cfg: Config, sql: str, params: dict[str, Any] | None = None) -> pd.DataFrame:
    # create_bqstorage_client=False: plain REST download, no extra API to enable
    return run_sql(cfg, sql, params).to_arrow(create_bqstorage_client=False).to_pandas()


def ensure_datasets(cfg: Config) -> None:
    c = client(cfg)
    for ds in (cfg.raw, cfg.staging, cfg.curated, cfg.ops):
        d = bigquery.Dataset(ds)
        d.location = cfg.location
        c.create_dataset(d, exists_ok=True)


def conform(table: pa.Table, bq_schema: list[bigquery.SchemaField]) -> pa.Table:
    """Select + cast Arrow columns to the destination table's schema, so loads never
    depend on pandas dtype inference (all-null columns, ns timestamps, large_string...)."""
    cols = []
    for f in bq_schema:
        if f.name not in table.column_names:
            raise KeyError(f"column {f.name!r} missing from data being loaded")
        cols.append(table[f.name].cast(_ARROW_TYPES[f.field_type], safe=False))
    return pa.table(cols, names=[f.name for f in bq_schema])


def load_arrow(cfg: Config, table: pa.Table, table_id: str, truncate: bool) -> int:
    """Load an Arrow table into an EXISTING BigQuery table (a free batch load job)."""
    c = client(cfg)
    dest = c.get_table(table_id)
    table = conform(table, dest.schema)
    buf = io.BytesIO()
    pq.write_table(table, buf, coerce_timestamps="us", allow_truncated_timestamps=True)
    buf.seek(0)
    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        schema=dest.schema,
        write_disposition=(bigquery.WriteDisposition.WRITE_TRUNCATE if truncate
                           else bigquery.WriteDisposition.WRITE_APPEND),
    )
    c.load_table_from_file(buf, dest, job_config=job_config).result()
    return table.num_rows


def load_df(cfg: Config, df: pd.DataFrame, table_id: str, truncate: bool) -> int:
    return load_arrow(cfg, pa.Table.from_pandas(df, preserve_index=False), table_id, truncate)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def read_parquet(path: Path) -> pa.Table:
    return pq.read_table(path)
