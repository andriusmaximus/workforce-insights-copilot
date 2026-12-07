"""Run the component-5 models and refresh the curated ml_* tables.

    python -m ml.run                       # BigQuery: read marts, write ml_* tables (needs GCP_PROJECT + ADC)
    python -m ml.run --dry-run             # same reads, print what would be written
    python -m ml.run --local data/raw      # offline on generator Parquet (prints a summary, writes nothing)

Writes go to `_build_<table>` first and are swapped in with the pipeline's DELETE + INSERT refresh (never
CREATE OR REPLACE on the live table), so row policies, policy tags and grants survive. Run
`python -m semantic.enforce --apply` once after the first build so the new tables get their policies."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from . import automation, drift, local, savings
from .config import MODEL_VERSION

TABLES = ["ml_task_clusters", "ml_role_automation", "ml_vendor_drift", "ml_spend_forecast",
          "ml_automation_savings", "ml_drift_recovery", "ml_anomalies"]


@dataclass
class Inputs:
    task_features: pd.DataFrame     # mart_task_features
    role_share: pd.DataFrame        # mart_role_task_share
    weekly: pd.DataFrame            # mart_vendor_weekly (vendor_id, week_start, active_workers, cost_usd, hours_billed, rate_variance_pct)
    billed_by_role: callable        # as_of -> worker_role, seniority, billed_hours_13w, billed_cost_13w
    timesheets: callable            # () -> timesheet_id, worker_id, vendor_id, week_start, hours_billed


def compute(inp: Inputs) -> tuple[dict[str, pd.DataFrame], dict]:
    """Pure: marts in, ml_* frames (DDL column order) out, plus run info."""
    weekly = inp.weekly.assign(week_start=pd.to_datetime(inp.weekly.week_start))
    as_of = drift.complete_weeks(weekly).week_start.max()

    clusters, cinfo = automation.cluster_tasks(inp.task_features)
    role_auto = automation.role_automation(inp.role_share, clusters)
    d = drift.detect_drift(weekly)
    bt = drift.backtest(weekly)
    fc = drift.add_intervals(drift.forecast_hours(weekly), bt["ratio_p10"], bt["ratio_p90"])
    sav = savings.automation_savings(role_auto, inp.role_share, clusters, inp.billed_by_role(as_of), as_of)
    rec = savings.drift_recovery(drift.complete_weeks(weekly), d, fc)

    an = drift.detect_anomalies(inp.timesheets())
    an = an[pd.to_datetime(an.week_start) <= as_of]

    tag = {"as_of_week": as_of.date(), "model_version": MODEL_VERSION}
    out = {
        "ml_task_clusters": clusters.assign(candidate_flag=clusters.is_candidate.astype(int), **tag)[
            ["task_id", "task_name", "department", "cluster_id", "cluster_label", "automation_score",
             "is_candidate", "candidate_flag", "total_hours", "as_of_week", "model_version"]],
        "ml_role_automation": role_auto.assign(**tag)[
            ["worker_role", "seniority", "candidate_share", "logged_hours", "as_of_week", "model_version"]],
        "ml_vendor_drift": d.assign(drift_flag=1, model_version=MODEL_VERSION)[
            ["vendor_id", "as_of_week", "first_flag_week", "current_variance_pct", "weeks_flagged",
             "severity", "drift_flag", "model_version"]],
        "ml_spend_forecast": fc.assign(**tag)[
            ["vendor_id", "forecast_week", "forecast_hours", "forecast_spend_usd", "spend_lo_usd",
             "spend_hi_usd", "as_of_week", "model_version"]],
        "ml_automation_savings": sav.assign(model_version=MODEL_VERSION),
        "ml_drift_recovery": rec.assign(model_version=MODEL_VERSION),
        "ml_anomalies": an.assign(anomaly_flag=1, **tag)[
            ["timesheet_id", "vendor_id", "week_start", "score", "anomaly_flag", "as_of_week", "model_version"]],
    }
    for df in out.values():           # BigQuery DATE columns want python dates
        for c in df.columns:
            if c in ("as_of_week", "first_flag_week", "forecast_week", "week_start"):
                df[c] = pd.to_datetime(df[c]).dt.date
    return out, {"as_of_week": str(as_of.date()), "clusters": cinfo, "forecast_backtest": bt}


def write_table(cfg, name: str, df: pd.DataFrame) -> int:
    """Build -> refresh in place. Mirrors steps.build_mart: the live table (created by sql/ddl/ml.sql)
    is never replaced, so enforcement survives."""
    from pipeline import bq, steps
    build = f"_build_{name}"
    bq.run_sql(cfg, f"CREATE OR REPLACE TABLE `{{curated}}.{build}` AS SELECT * FROM `{{curated}}.{name}` WHERE FALSE;")
    try:
        if len(df):
            bq.load_df(cfg, df, f"{cfg.curated}.{build}", truncate=True)
        bq.run_sql(cfg, steps.refresh_sql(name))
    finally:
        bq.run_sql(cfg, f"DROP TABLE IF EXISTS `{{curated}}.{build}`;")
    return len(df)


def bq_inputs(cfg) -> Inputs:
    from pipeline import bq
    q = lambda s, p=None: bq.query_df(cfg, s, p)       # noqa: E731
    weekly = q("SELECT vendor_id, week_start, active_workers, cost_usd, hours_billed, rate_variance_pct "
               "FROM `{curated}.mart_vendor_weekly`")
    weekly["week_start"] = pd.to_datetime(weekly.week_start)

    def billed(as_of):
        lo = (pd.Timestamp(as_of) - pd.Timedelta(weeks=12)).date()
        return q("SELECT worker_role, seniority, SUM(hours_billed) AS billed_hours_13w, SUM(cost_usd) AS billed_cost_13w "
                 "FROM `{curated}.fct_timesheet` WHERE week_start BETWEEN @lo AND @hi GROUP BY worker_role, seniority",
                 {"lo": lo, "hi": pd.Timestamp(as_of).date()})
    return Inputs(q("SELECT * FROM `{curated}.mart_task_features`"),
                  q("SELECT * FROM `{curated}.mart_role_task_share`"), weekly, billed,
                  lambda: q("SELECT timesheet_id, worker_id, vendor_id, week_start, hours_billed "
                            "FROM `{curated}.fct_timesheet`"))


def local_inputs(data_dir: Path) -> Inputs:
    t = local.load(data_dir)
    f = local.fct_timesheet(t)
    return Inputs(local.task_features(t), local.role_task_share(t), local.vendor_weekly(f),
                  lambda as_of: local.billed_13w(f, as_of), lambda: f)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="compute from BigQuery marts but write nothing")
    ap.add_argument("--local", type=Path, help="run offline on generator Parquet in this directory")
    a = ap.parse_args()

    cfg = None
    if a.local:
        inp = local_inputs(a.local)
    else:
        from pipeline.config import load_config
        from pipeline import bq
        cfg = load_config()
        bq.run_sql_file(cfg, "ddl/ml.sql")            # idempotent: CREATE TABLE IF NOT EXISTS
        inp = bq_inputs(cfg)
    out, info = compute(inp)
    print(f"as_of_week={info['as_of_week']} clusters={info['clusters']['k']} "
          f"candidates={info['clusters']['n_candidates']} backtest={info['forecast_backtest']}")
    for name, df in out.items():
        if a.local or a.dry_run:
            print(f"{name:24s} {len(df):>5d} rows (not written)")
        else:
            print(f"{name:24s} {write_table(cfg, name, df):>5d} rows written")
    if cfg and not a.dry_run:
        print("next: python -m semantic.enforce --apply (first run) and semantic.publish.publish(cfg)")


if __name__ == "__main__":
    main()
