"""Extended-workforce load (manual trigger): raw -> staging -> curated marts, with data-quality gates.

    init_warehouse -> resolve_window
        -> raw load (dimensions | timesheets | task_logs) -> dq_raw
        -> staging (dimensions | timesheets | task_logs)  -> dq_staging
        -> fct_timesheet -> (5 marts in parallel)
        -> ml (component 5: clusters, drift, forecast, savings) -> publish_semantic (column descriptions) -> enforce_access (policy tags, row policies, grants) -> dq_curated

No schedule: the synthetic feed is finite (2024-01-01..2026-01-22), so the DAG is triggered by hand.
Single day : {"full_history": false} loads the files for the logical date.
Full load  : {"full_history": true} loads every day from 2024-01-01 up to the logical date in one
             run (avoids 700+ separate runs). Both modes rebuild all marts.
All business logic lives in the `pipeline` package so the same code runs without Airflow.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from airflow.sdk import Param, dag, task, task_group

from pipeline import steps
from pipeline.config import load_config

DEFAULT_ARGS = {
    "owner": "data-eng",
    "retries": 2,
    "retry_delay": timedelta(minutes=2),
}


def _window(w: dict) -> tuple[date, date]:
    return date.fromisoformat(w["date_from"]), date.fromisoformat(w["date_to"])


@dag(
    dag_id="workforce_daily",
    description="Raw -> staging -> curated load (manual trigger) for the Workforce Insights Copilot",
    schedule=None,            # manual only: the synthetic feed is finite (2024-01-01..2026-01-22)
    start_date=datetime(2024, 1, 1),
    catchup=False,            # historical loads: params.full_history
    max_active_runs=1,        # runs share the same BigQuery tables; never overlap
    default_args=DEFAULT_ARGS,
    params={"full_history": Param(False, type="boolean",
                                  description="Load every day from 2024-01-01 up to the logical date.")},
    tags=["workforce", "bigquery"],
)
def workforce_daily():
    @task
    def init_warehouse():
        steps.init_warehouse(load_config())

    @task
    def resolve_window(logical_date=None, dag_run=None, params=None) -> dict:
        # Airflow 3: manually triggered runs may have no logical_date -> fall back to run time
        day = (logical_date or dag_run.run_after).date()
        d_from, d_to = steps.resolve_window(day, bool(params["full_history"]))
        return {"date_from": d_from.isoformat(), "date_to": d_to.isoformat()}

    # ---- raw ----------------------------------------------------------------
    @task_group(group_id="raw")
    def raw(w):
        @task
        def dimensions(w: dict, run_id=None):
            steps.load_raw_dimensions(load_config(), run_id, _window(w)[1])

        @task
        def fact(table: str, w: dict, run_id=None):
            steps.load_raw_facts(load_config(), table, run_id, *_window(w))

        dimensions(w)
        fact.override(task_id="timesheets")("timesheets", w)
        fact.override(task_id="task_logs")("task_logs", w)

    @task
    def dq(layer: str, w: dict, run_id=None):
        steps.run_dq(load_config(), layer, run_id, *_window(w))

    # ---- staging ------------------------------------------------------------
    @task_group(group_id="staging")
    def stage(w):
        @task
        def dimensions(w: dict, run_id=None):
            steps.stage_dimensions(load_config(), run_id, _window(w)[1])

        @task
        def timesheets(w: dict, run_id=None):
            steps.stage_timesheets(load_config(), run_id, *_window(w))

        @task
        def task_logs(w: dict, run_id=None):
            steps.stage_task_logs(load_config(), run_id, *_window(w))

        dimensions(w)
        timesheets(w)
        task_logs(w)

    # ---- curated marts ------------------------------------------------------
    @task
    def mart(name: str, w: dict, run_id=None):
        steps.build_mart(load_config(), name, run_id, _window(w)[1])

    @task
    def ml(w: dict, run_id=None):
        steps.run_ml(load_config(), run_id, _window(w)[1])

    @task
    def publish_semantic(w: dict, run_id=None):
        steps.publish_semantic(load_config(), run_id, _window(w)[1])

    @task
    def enforce_access(w: dict, run_id=None):
        steps.enforce_access(load_config(), run_id, _window(w)[1])

    init = init_warehouse()
    w = resolve_window()
    dq_raw = dq.override(task_id="dq_raw")("raw", w)
    dq_staging = dq.override(task_id="dq_staging")("staging", w)
    dq_curated = dq.override(task_id="dq_curated")("curated", w)

    base = mart.override(task_id=steps.MARTS_BASE)(steps.MARTS_BASE, w)
    others = [mart.override(task_id=m)(m, w) for m in steps.MARTS if m != steps.MARTS_BASE]

    init >> w >> raw(w) >> dq_raw >> stage(w) >> dq_staging >> base >> others >> ml(w) >> publish_semantic(w) >> enforce_access(w) >> dq_curated


workforce_daily()
