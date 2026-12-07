"""Build mart-shaped frames from the generator's Parquet (mirrors sql/marts/*.sql closely enough for the
models). Used by ml.validate and tests so the ML code runs offline. Local only: reads ground truth nowhere."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def load(data_dir: Path) -> dict[str, pd.DataFrame]:
    names = ["vendors", "workers", "rate_cards", "timesheets", "tasks", "task_logs"]
    t = {n: pd.read_parquet(Path(data_dir) / f"{n}.parquet") for n in names}
    ts = t["timesheets"].drop_duplicates("timesheet_id").copy()
    ts["week_start"] = pd.to_datetime(ts.week_start)
    t["timesheets"] = ts
    return t


def fct_timesheet(t: dict) -> pd.DataFrame:
    w = t["workers"][["worker_id", "role", "seniority"]].rename(columns={"role": "worker_role"})
    rc = t["rate_cards"][["rate_card_id", "hourly_rate"]].rename(columns={"hourly_rate": "rate_card_rate"})
    f = t["timesheets"].merge(rc, on="rate_card_id", how="left").merge(w, on="worker_id", how="left")
    f["is_complete"] = f.hours_productive.notna()
    return f


def vendor_weekly(fct: pd.DataFrame) -> pd.DataFrame:
    d = fct.assign(num=np.where(fct.rate_card_rate.notna(), fct.billed_rate * fct.hours_billed, np.nan),
                   den=np.where(fct.billed_rate.notna(), fct.rate_card_rate * fct.hours_billed, np.nan))
    g = d.groupby(["vendor_id", "week_start"]).agg(
        active_workers=("worker_id", "nunique"), cost_usd=("cost_usd", "sum"),
        hours_billed=("hours_billed", "sum"), num=("num", "sum"), den=("den", "sum")).reset_index()
    g["rate_variance_pct"] = g.num / g.den.replace(0, np.nan) - 1
    return g.drop(columns=["num", "den"])


def task_features(t: dict) -> pd.DataFrame:
    l = t["task_logs"].drop_duplicates("log_id")
    g = l.groupby("task_id").agg(log_count=("log_id", "count"), total_hours=("duration_minutes", lambda s: s.sum() / 60),
                                 avg_duration_minutes=("duration_minutes", "mean"),
                                 sd=("duration_minutes", "std"), rework_rate=("rework_flag", "mean"),
                                 avg_handoffs=("handoffs", "mean")).reset_index()
    g["duration_cv"] = g.sd / g.avg_duration_minutes
    return t["tasks"].merge(g.drop(columns="sd"), on="task_id", how="left")


def role_task_share(t: dict) -> pd.DataFrame:
    l = t["task_logs"].drop_duplicates("log_id").merge(
        t["workers"][["worker_id", "role", "seniority"]].rename(columns={"role": "worker_role"}), on="worker_id")
    g = l.groupby(["worker_role", "seniority", "task_id"]).duration_minutes.sum().div(60).rename("logged_hours")
    return g.reset_index()


def billed_13w(fct: pd.DataFrame, as_of) -> pd.DataFrame:
    lo = pd.Timestamp(as_of) - pd.Timedelta(weeks=12)
    d = fct[(fct.week_start >= lo) & (fct.week_start <= as_of)]
    return (d.groupby(["worker_role", "seniority"]).agg(billed_hours_13w=("hours_billed", "sum"),
                                                        billed_cost_13w=("cost_usd", "sum")).reset_index())
