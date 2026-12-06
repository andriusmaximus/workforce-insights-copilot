"""Data-quality checks run after every load (nulls, duplicates, freshness, volume,
referential integrity, ranges, reconciliation).

Each check is one SQL query returning a single number named `metric`. It passes when
min_allowed <= metric <= max_allowed. Results are always written to ops.dq_results; the task
fails afterwards only if an `error`-severity check failed (`warn` is recorded but non-blocking).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from . import bq
from .config import Config


class DataQualityError(RuntimeError):
    pass


@dataclass(frozen=True)
class Check:
    layer: str
    table: str
    name: str
    check_type: str       # nulls | duplicates | freshness | volume | integrity | range | reconciliation
    severity: str         # error | warn
    sql: str              # returns one row with column `metric`
    max_allowed: float | None = None
    min_allowed: float | None = None


def _window(table: str) -> str:
    return f"FROM `{{raw}}.{table}` WHERE _load_date BETWEEN @date_from AND @date_to"


def _raw_checks() -> list[Check]:
    c: list[Check] = []
    # --- facts (scoped to the loaded window) --------------------------------
    for table, key, null_cols in [
        ("timesheets", "timesheet_id", ["timesheet_id", "worker_id", "vendor_id", "week_start"]),
        ("task_logs", "log_id", ["log_id", "worker_id", "task_id", "log_date"]),
    ]:
        nulls = " OR ".join(f"{col} IS NULL" for col in null_cols)
        c += [
            # Timesheets only arrive Tue-Thu, so an empty day is normal -> warn, not error.
            Check("raw", table, "rows_in_window", "volume", "warn",
                  f"SELECT COUNT(*) AS metric {_window(table)}", min_allowed=1),
            Check("raw", table, "null_keys", "nulls", "error",
                  f"SELECT COUNTIF({nulls}) AS metric {_window(table)}", max_allowed=0),
            Check("raw", table, "duplicate_keys", "duplicates", "warn",
                  f"SELECT COUNT(*) - COUNT(DISTINCT {key}) AS metric {_window(table)}", max_allowed=0),
            Check("raw", table, "freshness_days_behind", "freshness", "warn",
                  f"SELECT DATE_DIFF(@date_to, MAX(_load_date), DAY) AS metric "
                  f"FROM `{{raw}}.{table}` WHERE _load_date <= @date_to", max_allowed=4),
        ]
    c.append(Check("raw", "timesheets", "null_rate_hours_productive", "nulls", "warn",
                   f"SELECT COALESCE(SAFE_DIVIDE(COUNTIF(hours_productive IS NULL), COUNT(*)), 0) AS metric "
                   f"{_window('timesheets')}", max_allowed=0.005))
    # --- dimensions (full snapshots) ------------------------------------------
    for table, pk in [("vendors", "vendor_id"), ("cost_centers", "cost_center_id"),
                      ("rate_cards", "rate_card_id"), ("workers", "worker_id"),
                      ("engagements", "engagement_id"), ("tasks", "task_id")]:
        c += [
            Check("raw", table, "row_count", "volume", "error",
                  f"SELECT COUNT(*) AS metric FROM `{{raw}}.{table}`", min_allowed=1),
            Check("raw", table, "duplicate_keys", "duplicates", "error",
                  f"SELECT COUNT(*) - COUNT(DISTINCT {pk}) AS metric FROM `{{raw}}.{table}`", max_allowed=0),
        ]
    return c


def _orphans(child: str, col: str, parent: str, parent_key: str | None = None) -> Check:
    pk = parent_key or col
    return Check("staging", child, f"orphan_{col}", "integrity", "error",
                 f"SELECT COUNT(*) AS metric FROM `{{staging}}.{child}` c "
                 f"LEFT JOIN `{{staging}}.{parent}` p ON c.{col} = p.{pk} WHERE p.{pk} IS NULL",
                 max_allowed=0)


def _staging_checks() -> list[Check]:
    c: list[Check] = []
    for table, pk in [("vendors", "vendor_id"), ("cost_centers", "cost_center_id"),
                      ("rate_cards", "rate_card_id"), ("workers", "worker_id"),
                      ("engagements", "engagement_id"), ("tasks", "task_id"),
                      ("timesheets", "timesheet_id"), ("task_logs", "log_id")]:
        c += [
            Check("staging", table, "duplicate_keys", "duplicates", "error",
                  f"SELECT COUNT(*) - COUNT(DISTINCT {pk}) AS metric FROM `{{staging}}.{table}`", max_allowed=0),
            Check("staging", table, "null_keys", "nulls", "error",
                  f"SELECT COUNTIF({pk} IS NULL) AS metric FROM `{{staging}}.{table}`", max_allowed=0),
        ]
    c += [
        _orphans("timesheets", "vendor_id", "vendors"),
        _orphans("timesheets", "worker_id", "workers"),
        _orphans("timesheets", "rate_card_id", "rate_cards"),
        _orphans("timesheets", "cost_center_id", "cost_centers"),
        _orphans("task_logs", "task_id", "tasks"),
        _orphans("task_logs", "worker_id", "workers"),
        Check("staging", "timesheets", "hours_billed_out_of_range", "range", "warn",
              "SELECT COUNTIF(hours_billed IS NULL OR hours_billed <= 0 OR hours_billed > 60) AS metric "
              "FROM `{staging}.timesheets`", max_allowed=0),
        Check("staging", "timesheets", "cost_matches_hours_x_rate", "range", "error",
              "SELECT COUNTIF(ABS(cost_usd - ROUND(hours_billed * billed_rate, 2)) > 0.02) AS metric "
              "FROM `{staging}.timesheets`", max_allowed=0),
        Check("staging", "timesheets", "incomplete_row_rate", "nulls", "warn",
              "SELECT COALESCE(SAFE_DIVIDE(COUNTIF(NOT is_complete), COUNT(*)), 0) AS metric "
              "FROM `{staging}.timesheets`", max_allowed=0.005),
        Check("staging", "timesheets", "pipeline_freshness_days", "freshness", "warn",
              "SELECT DATE_DIFF(CURRENT_DATE(), DATE(MAX(_loaded_at)), DAY) AS metric "
              "FROM `{staging}.timesheets`", max_allowed=1),
    ]
    return c


def _mart_checks() -> list[Check]:
    return [
        Check("curated", "fct_timesheet", "row_count_matches_staging", "reconciliation", "error",
              "SELECT ABS((SELECT COUNT(*) FROM `{curated}.fct_timesheet`) "
              "- (SELECT COUNT(*) FROM `{staging}.timesheets`)) AS metric", max_allowed=0),
        Check("curated", "mart_vendor_weekly", "cost_reconciles_to_staging", "reconciliation", "error",
              "SELECT ABS((SELECT SUM(cost_usd) FROM `{staging}.timesheets`) "
              "- (SELECT SUM(cost_usd) FROM `{curated}.mart_vendor_weekly`)) AS metric", max_allowed=1.0),
        Check("curated", "mart_vendor_weekly", "non_positive_cost_per_productive_hour", "range", "warn",
              "SELECT COUNTIF(cost_per_productive_hour <= 0) AS metric FROM `{curated}.mart_vendor_weekly`",
              max_allowed=0),
        Check("curated", "mart_vendor_weekly", "utilization_above_1", "range", "warn",
              "SELECT COUNTIF(utilization > 1) AS metric FROM `{curated}.mart_vendor_weekly`", max_allowed=0),
        Check("curated", "mart_attrition_monthly", "rate_outside_0_1", "range", "error",
              "SELECT COUNTIF(attrition_rate < 0 OR attrition_rate > 1) AS metric "
              "FROM `{curated}.mart_attrition_monthly`", max_allowed=0),
        Check("curated", "mart_tenure_cohorts", "retention_outside_0_1", "range", "error",
              "SELECT COUNTIF(retention_rate < 0 OR retention_rate > 1) AS metric "
              "FROM `{curated}.mart_tenure_cohorts`", max_allowed=0),
        Check("curated", "mart_task_features", "row_count", "volume", "error",
              "SELECT COUNT(*) AS metric FROM `{curated}.mart_task_features`", min_allowed=1),
        Check("curated", "mart_cost_center_monthly", "row_count", "volume", "error",
              "SELECT COUNT(*) AS metric FROM `{curated}.mart_cost_center_monthly`", min_allowed=1),
    ]


CHECKS = {"raw": _raw_checks, "staging": _staging_checks, "curated": _mart_checks}


def _evaluate(check: Check, metric) -> tuple[bool, str]:
    if metric is None:
        return False, "metric is NULL (empty input?)"
    if check.min_allowed is not None and metric < check.min_allowed:
        return False, f"{metric} < min {check.min_allowed}"
    if check.max_allowed is not None and metric > check.max_allowed:
        return False, f"{metric} > max {check.max_allowed}"
    return True, ""


def run_checks(cfg: Config, layer: str, date_from: date, date_to: date, run_id: str) -> pd.DataFrame:
    params = {"date_from": date_from, "date_to": date_to}
    rows = []
    for chk in CHECKS[layer]():
        try:
            metric = bq.scalar(cfg, chk.sql, params)
            metric = None if metric is None else float(metric)
            passed, detail = _evaluate(chk, metric)
        except Exception as exc:  # a check that cannot run is a failed check
            metric, passed, detail = None, False, f"check errored: {str(exc)[:300]}"
        rows.append({
            "run_id": run_id, "logical_date": date_to, "layer": chk.layer, "table_name": chk.table,
            "check_name": chk.name, "check_type": chk.check_type, "severity": chk.severity,
            "metric": metric, "min_allowed": chk.min_allowed, "max_allowed": chk.max_allowed,
            "passed": passed, "details": detail, "checked_at": bq.now_utc(),
        })
    df = pd.DataFrame(rows)
    bq.load_df(cfg, df, f"{cfg.ops}.dq_results", truncate=False)

    failed_errors = df[(~df.passed) & (df.severity == "error")]
    failed_warns = df[(~df.passed) & (df.severity == "warn")]
    print(f"[dq:{layer}] {len(df)} checks, {len(failed_errors)} errors, {len(failed_warns)} warnings")
    for r in failed_warns.itertuples():
        print(f"  WARN  {r.table_name}.{r.check_name}: {r.details}")
    if len(failed_errors):
        lines = [f"{r.table_name}.{r.check_name}: {r.details}" for r in failed_errors.itertuples()]
        raise DataQualityError(f"{layer} data-quality errors:\n  " + "\n  ".join(lines))
    return df


def all_checks_sql_rendered(cfg: Config) -> list[str]:
    """Used by tests: every check's SQL must render with no unresolved {tokens}."""
    return [bq.render(c.sql, cfg) for f in CHECKS.values() for c in f()]


__all__ = ["Check", "CHECKS", "DataQualityError", "run_checks"]
