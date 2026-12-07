"""Rate-card drift, row-level hours anomalies, and a hours/spend forecast. scikit-learn-free statistics on
curated-mart shaped frames (mart_vendor_weekly, fct_timesheet)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import assumptions


def complete_weeks(weekly: pd.DataFrame) -> pd.DataFrame:
    """Drop trailing weeks that look only partially loaded (total workers < 80% of the prior-4-week median)."""
    tot = weekly.groupby("week_start").active_workers.sum().sort_index()
    keep = list(tot.index)
    while len(keep) > 5:
        prior = tot.loc[keep[-5:-1]].median()
        if tot.loc[keep[-1]] < 0.8 * prior:
            keep.pop()
        else:
            break
    return weekly[weekly.week_start.isin(keep)]


def detect_drift(weekly: pd.DataFrame, a: dict | None = None) -> pd.DataFrame:
    """Per vendor: CUSUM on rate_variance_pct against target 0 (the rate card). Vendor-weeks with too few
    workers are skipped. Returns one row per vendor that is flagged as of the last complete week."""
    a = a or assumptions()["drift"]
    w = complete_weeks(weekly)
    as_of = w.week_start.max()
    rows = []
    for vid, g in w.sort_values("week_start").groupby("vendor_id"):
        g = g[(g.active_workers >= a["min_active_workers"]) & g.rate_variance_pct.notna()]
        if g.empty:
            continue
        s, first, flagged_weeks = 0.0, None, 0
        for wk, v in zip(g.week_start, g.rate_variance_pct):
            s = max(0.0, s + v - a["cusum_slack_pct"])
            if first is None and s > a["cusum_alarm"]:
                first = wk
            if first is not None and v > a["tolerance_pct"]:
                flagged_weeks += 1
        cur = float(g.rate_variance_pct.tail(4).mean())
        if first is not None and cur > a["tolerance_pct"]:
            sev = "high" if cur >= 0.15 else "medium" if cur >= 0.08 else "low"
            rows.append({"vendor_id": vid, "as_of_week": as_of, "first_flag_week": first,
                         "current_variance_pct": round(cur, 4), "weeks_flagged": int(flagged_weeks),
                         "severity": sev})
    cols = ["vendor_id", "as_of_week", "first_flag_week", "current_variance_pct", "weeks_flagged", "severity"]
    return pd.DataFrame(rows, columns=cols)


def month_index(fct_or_weekly: pd.DataFrame, col: str = "hours_billed") -> pd.Series:
    """Pooled seasonal index by calendar month: mean(hours per worker-week) / overall mean."""
    d = fct_or_weekly.assign(m=pd.to_datetime(fct_or_weekly.week_start).dt.month)
    per = d.groupby("m")[col].mean()
    return (per / per.mean())


def detect_anomalies(ts: pd.DataFrame, a: dict | None = None) -> pd.DataFrame:
    """One-sided per-worker detector: hours / (worker median x pooled month index) above a threshold.
    Workers with too little history are not scored. Output deliberately has no worker_id."""
    a = a or assumptions()["anomaly"]
    d = ts[["timesheet_id", "worker_id", "vendor_id", "week_start", "hours_billed"]].dropna().copy()
    d["m"] = pd.to_datetime(d.week_start).dt.month
    base = d.groupby("worker_id").hours_billed.transform("median")
    n = d.groupby("worker_id").hours_billed.transform("size")
    idx = (d.hours_billed / base).groupby(d.m).median()          # month index robust to the spikes
    d["ratio"] = d.hours_billed / (base * d.m.map(idx))
    d = d[n >= a["min_weeks"]]
    out = d[d.ratio >= a["ratio_threshold"]]
    return out[["timesheet_id", "vendor_id", "week_start"]].assign(score=out.ratio.round(3)).reset_index(drop=True)


def _season_index(weekly: pd.DataFrame) -> pd.Series:
    g = weekly.groupby("week_start", as_index=False).agg(h=("hours_billed", "sum"), w=("active_workers", "sum"))
    g["hpw"] = g.h / g.w
    return month_index(g.rename(columns={"hpw": "x"}), "x")


def forecast_hours(weekly: pd.DataFrame, horizon: int | None = None, level_weeks: int | None = None,
                   origin: pd.Timestamp | None = None) -> pd.DataFrame:
    """Per-vendor level (deseasonalised mean of last N weeks) x pooled monthly index. Flat level, no trend:
    with ~2 years of history a per-vendor trend is noise. Spend = hours x trailing billed cost/hour."""
    f = assumptions()["forecast"]
    horizon, level_weeks = horizon or f["horizon_weeks"], level_weeks or f["level_weeks"]
    w = complete_weeks(weekly)
    if origin is not None:
        w = w[w.week_start <= origin]
    idx = _season_index(w)
    last = w.week_start.max()
    fut = [last + pd.Timedelta(weeks=i) for i in range(1, horizon + 1)]
    rows = []
    for vid, g in w.sort_values("week_start").groupby("vendor_id"):
        t = g.tail(level_weeks)
        if len(t) < 4 or t.hours_billed.sum() <= 0:
            continue
        si = pd.to_datetime(t.week_start).dt.month.map(idx).values
        level = float((t.hours_billed.values / si).mean())
        cph = float(t.cost_usd.sum() / t.hours_billed.sum())
        for wk in fut:
            h = level * float(idx.get(wk.month, 1.0))
            rows.append({"vendor_id": vid, "forecast_week": wk, "forecast_hours": round(h, 1),
                         "forecast_spend_usd": round(h * cph, 2)})
    return pd.DataFrame(rows)


def backtest(weekly: pd.DataFrame, n_origins: int = 6, horizon: int = 13) -> dict:
    """Rolling-origin backtest vs a naive 'last N-week mean' baseline; returns MAPEs and the pooled
    multiplicative error quantiles used for intervals."""
    w = complete_weeks(weekly)
    weeks = sorted(w.week_start.unique())
    origins = weeks[-(horizon + 1) - 4 * (n_origins - 1)::4][:n_origins]
    errs, m_mape, n_mape = [], [], []
    for o in origins:
        fc = forecast_hours(w, horizon=horizon, origin=pd.Timestamp(o))
        act = w[w.week_start > o].groupby(["vendor_id", "week_start"]).hours_billed.sum().reset_index()
        if fc.empty or act.empty:
            continue
        j = fc.merge(act, left_on=["vendor_id", "forecast_week"], right_on=["vendor_id", "week_start"])
        base = (w[w.week_start <= o].sort_values("week_start").groupby("vendor_id").tail(8)
                .groupby("vendor_id").hours_billed.mean().rename("naive"))
        j = j.merge(base, on="vendor_id")
        j = j[j.hours_billed > 0]
        errs += list((j.hours_billed / j.forecast_hours).values)
        m_mape.append(float(((j.forecast_hours - j.hours_billed).abs() / j.hours_billed).mean()))
        n_mape.append(float(((j.naive - j.hours_billed).abs() / j.hours_billed).mean()))
    q = np.quantile(errs, [0.1, 0.9]) if errs else np.array([0.9, 1.1])
    return {"origins": len(m_mape), "mape_model": round(float(np.mean(m_mape)), 4) if m_mape else None,
            "mape_naive": round(float(np.mean(n_mape)), 4) if n_mape else None,
            "ratio_p10": round(float(q[0]), 4), "ratio_p90": round(float(q[1]), 4)}


def add_intervals(fc: pd.DataFrame, p10: float, p90: float) -> pd.DataFrame:
    """Bounds from backtest actual/forecast ratios, widened to always bracket the point forecast (the flat-level
    model under-forecasts when headcount grows, so p10 can sit above 1; the bias is reported, not hidden)."""
    out = fc.copy()
    out["spend_lo_usd"] = (out.forecast_spend_usd * min(p10, 1.0)).round(2)
    out["spend_hi_usd"] = (out.forecast_spend_usd * max(p90, 1.0)).round(2)
    return out
