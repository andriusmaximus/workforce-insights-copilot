"""Offline tests: no BigQuery, no Airflow needed. Run: python -m pytest -q"""
from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pytest

from pipeline import bq, dq, staging, steps
from pipeline.config import Config

ROOT = Path(__file__).resolve().parent.parent
CFG = Config(project="proj", prefix="t_")
NOW = pd.Timestamp("2025-01-01", tz="UTC")


def _ts(**over):
    base = dict(timesheet_id="T1", engagement_id="E1", worker_id="W1", vendor_id="V1", cost_center_id="CC1",
                rate_card_id="RC1", week_start=date(2024, 1, 1), hours_billed=40.0, hours_productive=32.0,
                billed_rate=50.0, cost_usd=2000.0, ingested_at=pd.Timestamp("2024-01-10", tz="UTC"),
                _load_date=date(2024, 1, 10), _source_file="2024-01-10.parquet")
    base.update(over)
    return base


def test_timesheets_dedupe_flags_and_clip():
    df = pd.DataFrame([
        _ts(),
        _ts(),                                                    # exact duplicate
        _ts(timesheet_id="T2", hours_productive=None),            # missing productive hours
        _ts(timesheet_id="T3", hours_productive=45.0),            # productive > billed
        _ts(timesheet_id=None),                                   # null key
    ])
    out, stats = staging.clean_timesheets(df, NOW)
    assert stats["duplicates_removed"] == 1
    assert stats["rows_dropped_null_key"] == 1
    assert stats["productive_clipped_to_billed"] == 1
    assert stats["incomplete_rows"] == 1
    assert sorted(out.timesheet_id) == ["T1", "T2", "T3"]
    assert out.set_index("timesheet_id").loc["T2", "is_complete"] == False  # noqa: E712
    assert out.set_index("timesheet_id").loc["T3", "hours_productive"] == 40.0
    assert "_source_file" not in out.columns and "_loaded_at" in out.columns


def test_workers_normalised():
    df = pd.DataFrame({
        "worker_id": ["W1", "W1", "W2"], "full_name": ["  Ann   Lee ", "Ann Lee", "Bo Kim"],
        "email": ["ANN@X.COM", "ann@x.com", "bo@x.com"], "end_date": [None, None, date(2024, 5, 1)],
        "status": ["active", "active", "active"], "_source_file": ["f"] * 3})
    out, stats = staging.clean_dimension("workers", df, NOW)
    assert stats["duplicates_removed"] == 1
    assert out.set_index("worker_id").loc["W2", "status"] == "terminated"
    assert out.set_index("worker_id").loc["W1", "email"] == "ann@x.com"


def test_task_logs_drop_bad_rows():
    df = pd.DataFrame({"log_id": ["L1", "L1", "L2", "L3"], "worker_id": ["W"] * 4, "task_id": ["T"] * 4,
                       "log_date": [date(2024, 1, 1)] * 4, "duration_minutes": [30, 30, 0, 15],
                       "rework_flag": [False] * 4, "handoffs": [0] * 4, "_source_file": ["f"] * 4})
    out, stats = staging.clean_task_logs(df, NOW)
    assert list(out.log_id) == ["L1", "L3"]
    assert stats["rows_dropped_nonpositive_duration"] == 1


def test_cleaned_output_conforms_to_bigquery_types():
    from google.cloud import bigquery as b
    schema = [b.SchemaField("timesheet_id", "STRING"), b.SchemaField("week_start", "DATE"),
              b.SchemaField("hours_productive", "FLOAT64"), b.SchemaField("ingested_at", "TIMESTAMP"),
              b.SchemaField("is_complete", "BOOL")]
    out, _ = staging.clean_timesheets(pd.DataFrame([_ts(), _ts(timesheet_id="T2", hours_productive=None)]), NOW)
    t = bq.conform(pa.Table.from_pandas(out, preserve_index=False), schema)
    assert [str(f.type) for f in t.schema] == ["string", "date32[day]", "double", "timestamp[us, tz=UTC]", "bool"]


def test_sql_files_render_without_leftover_tokens():
    files = list((ROOT / "sql").rglob("*.sql"))
    assert len(files) >= 11
    for f in files:
        rendered = bq.render(f.read_text(), CFG)
        assert "{raw}" not in rendered and "{staging}" not in rendered and "{curated}" not in rendered
        assert "{ops}" not in rendered and "{project}" not in rendered, f


def test_every_mart_has_a_sql_file_and_checks_render():
    for m in steps.MARTS:
        assert (ROOT / "sql" / "marts" / f"{m}.sql").exists()
    rendered = dq.all_checks_sql_rendered(CFG)
    assert len(rendered) > 40 and all("{" not in s for s in rendered)
    for layer, fn in dq.CHECKS.items():
        names = [(c.table, c.name) for c in fn()]
        assert len(names) == len(set(names)), f"duplicate check in {layer}"


def test_window_resolution():
    assert steps.resolve_window(date(2024, 3, 5)) == (date(2024, 3, 5), date(2024, 3, 5))
    assert steps.resolve_window(date(2024, 3, 5), True) == (date(2024, 1, 1), date(2024, 3, 5))


def test_dag_file_is_valid_python_and_uses_known_marts():
    src = (ROOT / "airflow" / "dags" / "workforce_daily.py").read_text()
    ast.parse(src)
    assert "steps.MARTS" in src


def test_ml_runs_after_marts_and_before_policies_are_applied():
    """publish_semantic and enforce_access read every entity's table, so the ml_* tables must exist first."""
    src = (ROOT / "airflow" / "dags" / "workforce_daily.py").read_text()
    chain = [l for l in src.splitlines() if ">> base >>" in l][0]
    assert chain.index("others") < chain.index("ml(w)") < chain.index("publish_semantic(w)") < chain.index("enforce_access(w)")
    assert "steps.run_ml" in src and callable(steps.run_ml)
    assert "scikit-learn" in (ROOT / "airflow" / "requirements.txt").read_text()
    assert "../ml:/opt/project/ml" in (ROOT / "airflow" / "docker-compose.override.yml").read_text()


@pytest.mark.parametrize("name", staging.DIMENSIONS)
def test_real_dimension_files_clean(name):
    path = ROOT / "data" / "raw" / f"{name}.parquet"
    if not path.exists():
        pytest.skip("run data_gen/generate.py first")
    df = pa.parquet.read_table(path).to_pandas()
    out, stats = staging.clean_dimension(name, df, NOW)
    assert stats["rows_out"] == stats["rows_in"] > 0


def test_marts_refresh_in_place_so_policies_survive():
    """CREATE OR REPLACE drops row policies and tags (measured), so each mart builds into a throwaway
    table and the live one is only ever refreshed by DML."""
    for m in steps.MARTS:
        sql = (ROOT / "sql" / "marts" / f"{m}.sql").read_text()
        out = steps.retarget_build_sql(sql, m)
        assert f"{{curated}}._build_{m}`" in out and out.count("CREATE OR REPLACE TABLE") == 1
        assert out.replace(f"_build_{m}", m) == sql                  # nothing else changed
    r = steps.refresh_sql("mart_vendor_weekly")
    assert r.startswith("BEGIN TRANSACTION") and r.rstrip().endswith("COMMIT TRANSACTION;")
    assert "DELETE FROM `{curated}.mart_vendor_weekly` WHERE TRUE" in r and "CREATE OR REPLACE" not in r
    with pytest.raises(ValueError):
        steps.retarget_build_sql("SELECT 1", "x")
