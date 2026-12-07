"""Dollar estimates with explicit assumptions (ml/assumptions.yaml). Automation savings are valued from
TIMESHEET volume at the billed rate; task logs only supply each role's candidate share (they are a sample,
~1% of timesheet hours, so their totals are not workload)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import assumptions

WEEKS_PER_MONTH = 52 / 12


def _share_ci(rs: pd.DataFrame, flags: pd.DataFrame, n: int, seed: int, lo: float, hi: float) -> pd.DataFrame:
    """Bootstrap the candidate share over (task) rows within each role/seniority."""
    m = rs.merge(flags[["task_id", "is_candidate"]], on="task_id")
    rng = np.random.default_rng(seed)
    rows = []
    for (role, sen), g in m.groupby(["worker_role", "seniority"]):
        h, c = g.logged_hours.values, g.is_candidate.values.astype(float)
        if h.sum() <= 0:
            continue
        i = rng.integers(0, len(g), (n, len(g)))
        s = (h[i] * c[i]).sum(1) / np.maximum(h[i].sum(1), 1e-9)
        rows.append({"worker_role": role, "seniority": sen,
                     "share_lo": float(np.percentile(s, lo)), "share_hi": float(np.percentile(s, hi))})
    return pd.DataFrame(rows, columns=["worker_role", "seniority", "share_lo", "share_hi"])


def automation_savings(role_auto: pd.DataFrame, role_share: pd.DataFrame, flags: pd.DataFrame,
                       billed: pd.DataFrame, as_of_week, a: dict | None = None) -> pd.DataFrame:
    """billed: worker_role, seniority, billed_hours_13w, billed_cost_13w (trailing 13 complete weeks)."""
    cfg = a or assumptions()
    au, bs = cfg["automation"], cfg["bootstrap"]
    ci = _share_ci(role_share, flags, bs["n"], bs["seed"], bs["low_pct"], bs["high_pct"])
    d = (role_auto.merge(billed, on=["worker_role", "seniority"], how="inner")
         .merge(ci, on=["worker_role", "seniority"], how="left"))
    d["share_lo"], d["share_hi"] = d.share_lo.fillna(d.candidate_share), d.share_hi.fillna(d.candidate_share)
    d = d[d.candidate_share >= au["min_candidate_share"]].copy()
    k = WEEKS_PER_MONTH / 13                                   # 13-week totals -> per month
    f, r = au["automatable_fraction"], au["realization_factor"]
    for sc, share in (("low", d.share_lo), ("base", d.candidate_share), ("high", d.share_hi)):
        d[f"monthly_hours_saved_{sc}"] = (d.billed_hours_13w * share * f[sc] * k).round(1)
        d[f"monthly_savings_usd_{sc}"] = (d.billed_cost_13w * share * f[sc] * r[sc] * k).round(2)
    d["implementation_cost_usd"] = float(au["implementation_cost_usd"])
    d["payback_months_base"] = (d.implementation_cost_usd / d.monthly_savings_usd_base.replace(0, np.nan)).round(1)
    d["as_of_week"] = as_of_week
    d["assumptions_version"] = int(cfg["version"])
    cols = ["worker_role", "seniority", "as_of_week", "candidate_share", "billed_hours_13w",
            "monthly_hours_saved_low", "monthly_hours_saved_base", "monthly_hours_saved_high",
            "monthly_savings_usd_low", "monthly_savings_usd_base", "monthly_savings_usd_high",
            "implementation_cost_usd", "payback_months_base", "assumptions_version"]
    return d[cols].sort_values("monthly_savings_usd_base", ascending=False).reset_index(drop=True)


def drift_recovery(weekly: pd.DataFrame, drift: pd.DataFrame, forecast: pd.DataFrame) -> pd.DataFrame:
    """Overbilling vs rate card for flagged vendors: cost x v/(1+v) per week (v = hours-weighted
    rate_variance_pct from mart_vendor_weekly). Projection assumes today's plateau variance continues.
    NOT additive with automation savings on the same vendors (overlap)."""
    if drift.empty:
        return pd.DataFrame(columns=["vendor_id", "as_of_week", "current_variance_pct", "overbilled_usd_13w",
                                     "overbilled_usd_annualized", "projected_overbilled_usd_next_13w"])
    as_of = drift.as_of_week.iloc[0]
    rows = []
    for _, r in drift.iterrows():
        g = weekly[(weekly.vendor_id == r.vendor_id) & (weekly.week_start <= as_of)].sort_values("week_start").tail(13)
        v = g.rate_variance_pct.fillna(0).clip(lower=0)
        over = float((g.cost_usd * v / (1 + v)).sum())
        cv = r.current_variance_pct
        proj = float(forecast.loc[forecast.vendor_id == r.vendor_id, "forecast_spend_usd"].sum() * cv / (1 + cv))
        rows.append({"vendor_id": r.vendor_id, "as_of_week": as_of, "current_variance_pct": cv,
                     "overbilled_usd_13w": round(over, 2), "overbilled_usd_annualized": round(over * 4, 2),
                     "projected_overbilled_usd_next_13w": round(proj, 2)})
    return pd.DataFrame(rows)
