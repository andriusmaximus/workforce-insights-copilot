"""The pipeline steps. Each function is one unit of work; the Airflow DAG and the local CLI
(python -m pipeline.run_local) call exactly the same functions."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pyarrow as pa

from . import bq, dq, staging
from .config import Config

HISTORY_START = date(2024, 1, 1)
FACTS = {"timesheets": "ts", "task_logs": "tl"}
MARTS = ["fct_timesheet", "mart_vendor_weekly", "mart_attrition_monthly",
         "mart_tenure_cohorts", "mart_cost_center_monthly", "mart_task_features"]
MARTS_BASE = "fct_timesheet"   # the other marts read from it


def resolve_window(logical_date: date, full_history: bool = False) -> tuple[date, date]:
    """Daily run -> just that day. Bulk/backfill run -> everything up to the logical date."""
    return (HISTORY_START if full_history else logical_date), logical_date


def _days(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def _audit(cfg: Config, run_id: str, logical_date: date, step: str, entries: list[dict]) -> None:
    rows = [{"run_id": run_id, "logical_date": logical_date, "step": step, "table_name": e["table"],
             "rows_in": int(e.get("rows_in", 0)), "rows_out": int(e.get("rows_out", 0)),
             "details": json.dumps({k: v for k, v in e.items() if k not in ("table", "rows_in", "rows_out")}),
             "recorded_at": bq.now_utc()} for e in entries]
    bq.load_df(cfg, pd.DataFrame(rows), f"{cfg.ops}.load_audit", truncate=False)


# --------------------------------------------------------------------------- setup
def init_warehouse(cfg: Config) -> None:
    """Idempotent: create datasets and CREATE TABLE IF NOT EXISTS for raw/staging/ops."""
    bq.ensure_datasets(cfg)
    for f in ("raw.sql", "staging.sql", "ops.sql"):
        bq.run_sql_file(cfg, f"ddl/{f}")


# --------------------------------------------------------------------------- raw
def _with_lineage(table: pa.Table, load_date: date, source: str) -> pa.Table:
    n = table.num_rows
    return (table
            .append_column("_load_date", pa.array([load_date] * n, pa.date32()))
            .append_column("_source_file", pa.array([source] * n, pa.string()))
            .append_column("_loaded_at", pa.array([bq.now_utc()] * n, pa.timestamp("us", tz="UTC"))))


def load_raw_dimensions(cfg: Config, run_id: str, logical_date: date) -> None:
    """Dimensions arrive as full snapshots: replace the raw table each run."""
    entries = []
    for name in staging.DIMENSIONS:
        path = cfg.data_dir / f"{name}.parquet"
        t = _with_lineage(bq.read_parquet(path), logical_date, path.name)
        bq.load_arrow(cfg, t, f"{cfg.raw}.{name}", truncate=True)
        entries.append({"table": f"raw.{name}", "rows_in": t.num_rows, "rows_out": t.num_rows})
    _audit(cfg, run_id, logical_date, "load_raw_dimensions", entries)


def load_raw_facts(cfg: Config, table: str, run_id: str, date_from: date, date_to: date) -> None:
    """Load one daily file per day in [date_from, date_to]. Idempotent: the window is deleted first,
    so re-running a day never duplicates rows."""
    folder = cfg.data_dir / f"{table}_daily"
    if not folder.exists():
        raise FileNotFoundError(f"{folder} not found. Run: python data_gen/generate.py --split-daily")
    tables, files = [], 0
    for day in _days(date_from, date_to):
        path = folder / f"{day.isoformat()}.parquet"
        if path.exists():
            tables.append(_with_lineage(bq.read_parquet(path), day, path.name))
            files += 1
    bq.run_sql(cfg, f"DELETE FROM `{{raw}}.{table}` WHERE _load_date BETWEEN @date_from AND @date_to",
               {"date_from": date_from, "date_to": date_to})
    rows = 0
    if tables:
        rows = bq.load_arrow(cfg, pa.concat_tables(tables), f"{cfg.raw}.{table}", truncate=False)
    else:
        print(f"[raw:{table}] no source file for {date_from}..{date_to} (nothing arrived)")
    _audit(cfg, run_id, date_to, f"load_raw_{table}",
           [{"table": f"raw.{table}", "rows_in": rows, "rows_out": rows,
             "files": files, "date_from": str(date_from), "date_to": str(date_to)}])


# --------------------------------------------------------------------------- staging
def stage_dimensions(cfg: Config, run_id: str, logical_date: date) -> None:
    entries = []
    for name in staging.DIMENSIONS:
        raw = bq.query_df(cfg, f"SELECT * FROM `{{raw}}.{name}`")
        clean, stats = staging.clean_dimension(name, raw, bq.now_utc())
        bq.load_df(cfg, clean, f"{cfg.staging}.{name}", truncate=True)
        entries.append({"table": f"staging.{name}", **stats})
    _audit(cfg, run_id, logical_date, "stage_dimensions", entries)


def _stage_fact(cfg: Config, table: str, cleaner, upsert_sql: str, run_id: str,
                date_from: date, date_to: date) -> None:
    raw = bq.query_df(cfg,
                      f"SELECT * FROM `{{raw}}.{table}` WHERE _load_date BETWEEN @date_from AND @date_to",
                      {"date_from": date_from, "date_to": date_to})
    clean, stats = cleaner(raw, bq.now_utc())
    if len(clean):
        bq.load_df(cfg, clean, f"{cfg.staging}._batch_{table}", truncate=True)
        bq.run_sql_file(cfg, upsert_sql)
    _audit(cfg, run_id, date_to, f"stage_{table}", [{"table": f"staging.{table}", **stats}])


def stage_timesheets(cfg: Config, run_id: str, date_from: date, date_to: date) -> None:
    _stage_fact(cfg, "timesheets", staging.clean_timesheets, "staging/upsert_timesheets.sql",
                run_id, date_from, date_to)


def stage_task_logs(cfg: Config, run_id: str, date_from: date, date_to: date) -> None:
    _stage_fact(cfg, "task_logs", staging.clean_task_logs, "staging/upsert_task_logs.sql",
                run_id, date_from, date_to)


# --------------------------------------------------------------------------- marts / dq
def build_mart(cfg: Config, name: str, run_id: str, logical_date: date) -> None:
    """Marts are small, so each run fully rebuilds them (CREATE OR REPLACE ... AS SELECT)."""
    bq.run_sql_file(cfg, f"marts/{name}.sql")
    rows = bq.scalar(cfg, f"SELECT COUNT(*) FROM `{{curated}}.{name}`")
    _audit(cfg, run_id, logical_date, "build_mart", [{"table": f"curated.{name}", "rows_out": rows}])


def publish_semantic(cfg: Config, run_id: str, logical_date: date) -> None:
    """Re-apply table/column descriptions from the semantic layer (marts are rebuilt each run)."""
    from semantic.publish import publish
    n = publish(cfg)
    _audit(cfg, run_id, logical_date, "publish_semantic", [{"table": "curated.*", "rows_out": n}])


def run_dq(cfg: Config, layer: str, run_id: str, date_from: date, date_to: date) -> None:
    dq.run_checks(cfg, layer, date_from, date_to, run_id)
