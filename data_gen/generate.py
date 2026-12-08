#!/usr/bin/env python3
"""Synthetic extended-workforce data generator for "Workforce Insights Copilot".

ALL DATA IS SYNTHETIC. No real people, vendors or costs are used. Names/emails come
from Faker; every other value is drawn from seeded random distributions.

Outputs Parquet files (DATE columns are real dates) to data/raw/:
    vendors, cost_centers, rate_cards, workers, engagements, timesheets,
    tasks, task_logs
plus _ground_truth.json (the structure we planted, for validating the ML/eval
work later; do NOT load it into BigQuery or expose it to the NL2SQL agent).

Planted structure
  * Seasonality in weekly hours (Dec/Aug dips, Q4 and spring peaks).
  * Vendor rate differences, incl. one cheap-but-unproductive vendor and one
    premium-but-efficient vendor (cost per productive hour ranking != rate ranking).
  * 3 vendors drift above their rate card (ramping over 6 months).
  * 2 vendors with rising attrition.
  * 4 hidden task archetypes (repetitive / complex / coordination / semi-structured)
    so clustering has something real to find.
  * A few hours spikes (anomalies).
  * Optional data-quality mess: duplicates, null hours, late-arriving rows.

Usage:
    python data_gen/generate.py                  # default seed 42, ~300k timesheets
    python data_gen/generate.py --seed 7 --split-daily
    python data_gen/generate.py --no-mess        # clean data
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

START = pd.Timestamp("2024-01-01")  # a Monday
END = pd.Timestamp("2025-12-31")

# role -> (base hourly USD, P[repetitive, complex, coordination, semi-structured])
ROLES = {
    "Data Entry Clerk":       (25,  [.65, .02, .08, .25]),
    "Admin Assistant":        (30,  [.55, .03, .17, .25]),
    "Customer Support Agent": (32,  [.55, .05, .15, .25]),
    "HR Coordinator":         (45,  [.30, .10, .30, .30]),
    "QA Analyst":             (55,  [.25, .10, .15, .50]),
    "Finance Analyst":        (68,  [.30, .10, .10, .50]),
    "Business Analyst":       (70,  [.10, .20, .30, .40]),
    "Designer":               (75,  [.05, .40, .25, .30]),
    "Data Engineer":          (85,  [.15, .40, .10, .35]),
    "Software Engineer":      (90,  [.05, .55, .10, .30]),
    "Project Manager":        (95,  [.05, .15, .60, .20]),
    "Security Analyst":       (100, [.10, .50, .10, .30]),
}
SENIORITY = {"Junior": 0.75, "Mid": 1.0, "Senior": 1.35, "Lead": 1.65}
SENIORITY_P = [.25, .40, .25, .10]

SEASON = {1: .98, 2: 1.0, 3: 1.02, 4: 1.03, 5: 1.02, 6: 1.0,
          7: .96, 8: .92, 9: 1.02, 10: 1.05, 11: 1.03, 12: .85}

DEPARTMENTS = ["Finance", "HR", "IT", "Operations", "Customer Care", "Marketing",
               "Legal", "Procurement", "Product", "Security"]
REGIONS = ["NA", "EMEA", "APAC", "LATAM"]

# archetype -> (mean minutes, cv, judgement range, structured range, rework p, handoffs lambda, task names)
ARCHETYPES = {
    "repetitive": (25, 0.20, (1, 2), (.85, .98), .03, 0.2, [
        "Invoice data entry", "Timesheet reconciliation", "Report formatting",
        "Ticket triage tagging", "Password reset handling", "Address validation",
        "Purchase order matching", "Weekly KPI report refresh", "Data migration checks",
        "Duplicate record cleanup", "Standard email responses", "Access request provisioning"]),
    "complex": (240, 0.50, (4, 5), (.10, .40), .15, 1.5, [
        "Architecture design", "Vendor negotiation", "Incident root-cause analysis",
        "Threat modeling", "Custom ETL development", "Contract review",
        "Performance tuning", "Requirements discovery", "Code review of core services",
        "Regulatory impact assessment"]),
    "coordination": (60, 0.45, (3, 3), (.30, .50), .08, 3.0, [
        "Stakeholder status meeting", "Sprint planning", "Vendor sync call",
        "Workshop facilitation", "Onboarding coordination", "Escalation handling",
        "Cross-team dependency tracking", "Steering committee prep"]),
    "semi_structured": (90, 0.35, (2, 3), (.60, .80), .08, 0.8, [
        "Monthly variance analysis", "Test case authoring", "Dashboard maintenance",
        "Ad-hoc data pull", "Policy document drafting", "Candidate shortlist review",
        "Bug triage and repro", "Budget forecast update", "Knowledge base article update",
        "Quality audit sampling"]),
}
ARCH_NAMES = list(ARCHETYPES)


def to_date_cols(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Convert datetime columns to python dates (-> Parquet date32 -> BigQuery DATE)."""
    df = df.copy()
    for c in cols:
        s = pd.to_datetime(df[c]).dt.date.astype("object")
        df[c] = s.where(pd.Series(pd.to_datetime(df[c]).notna().values, index=df.index), None)
    return df


def snap_weekday(ts: pd.Series) -> pd.Series:
    dow = ts.dt.day_of_week
    return ts + pd.to_timedelta(np.where(dow >= 5, 7 - dow, 0), unit="D")


def monday(ts: pd.Series) -> pd.Series:
    return ts - pd.to_timedelta(ts.dt.day_of_week, unit="D")


def lognormal_from_mean_cv(rng, mean, cv):
    sigma = np.sqrt(np.log1p(np.square(cv)))
    mu = np.log(mean) - sigma**2 / 2
    return rng.lognormal(mu, sigma)


# ----------------------------------------------------------------------------
def gen_dimensions(rng, fake, n_vendors, truth):
    # vendors ------------------------------------------------------------
    used, names = set(), []
    suffixes = ["Staffing", "Talent", "Workforce", "Consulting", "Resources", "Partners", "Solutions"]
    while len(names) < n_vendors:
        nm = f"{fake.last_name()} {rng.choice(suffixes)}"
        if nm not in used:
            used.add(nm)
            names.append(nm)
    vendors = pd.DataFrame({
        "vendor_id": [f"V{i+1:03d}" for i in range(n_vendors)],
        "vendor_name": names,
        "vendor_type": rng.choice(["Staffing Agency", "Consulting Vendor", "Freelance Platform", "Managed Service"], n_vendors),
        "country": rng.choice(["US", "UK", "DE", "IN", "PL", "BR", "PH", "CA"], n_vendors),
        "contract_start": START - pd.to_timedelta(rng.integers(30, 1500, n_vendors), unit="D"),
    })
    vendors["rate_multiplier"] = np.clip(rng.lognormal(0, .12, n_vendors), .8, 1.3).round(3)
    vendors["productive_ratio"] = np.clip(rng.normal(.80, .05, n_vendors), .66, .90).round(3)
    vendors["base_attrition"] = rng.uniform(.008, .018, n_vendors).round(4)
    vendors["attr_slope"] = 0.0
    vendors["drift_pct"] = 0.0
    vendors["drift_start"] = pd.NaT

    perm = rng.permutation(vendors.vendor_id.values)
    drift_ids, rising_ids, cheap_id, premium_id = perm[:3], perm[3:5], perm[5], perm[6]
    drift_specs = [(.12, "2024-07-01"), (.16, "2024-10-01"), (.20, "2025-03-01")]
    for vid, (pct, start) in zip(drift_ids, drift_specs):
        vendors.loc[vendors.vendor_id == vid, ["drift_pct", "drift_start"]] = [pct, pd.Timestamp(start)]
    vendors.loc[vendors.vendor_id.isin(rising_ids), "attr_slope"] = 0.10
    vendors.loc[vendors.vendor_id == cheap_id, ["rate_multiplier", "productive_ratio"]] = [.78, .58]
    vendors.loc[vendors.vendor_id == premium_id, ["rate_multiplier", "productive_ratio"]] = [1.25, .93]
    vendors["drift_start"] = pd.to_datetime(vendors["drift_start"])

    truth["rate_drift_vendors"] = [
        {"vendor_id": v, "max_drift_pct": p, "drift_start": s, "ramp_months": 6}
        for v, (p, s) in zip(drift_ids, drift_specs)]
    truth["rising_attrition_vendors"] = list(rising_ids)
    truth["cheap_but_unproductive_vendor"] = cheap_id
    truth["premium_but_efficient_vendor"] = premium_id

    # which roles each vendor supplies
    role_list = list(ROLES)
    vendor_roles = {v: list(rng.choice(role_list, rng.integers(7, 12), replace=False)) for v in vendors.vendor_id}

    # cost centers -------------------------------------------------------
    cc = pd.DataFrame({
        "cost_center_id": [f"CC{i+1:02d}" for i in range(15)],
        "cost_center_name": [f"{DEPARTMENTS[i % len(DEPARTMENTS)]} - {REGIONS[i % len(REGIONS)]}" for i in range(15)],
        "department": [DEPARTMENTS[i % len(DEPARTMENTS)] for i in range(15)],
        "region": [REGIONS[i % len(REGIONS)] for i in range(15)],
        "annual_budget_usd": (rng.uniform(.8, 6, 15) * 1e6).round(-3),
    })

    # rate cards (versioned by year) --------------------------------------
    rows = []
    years = list(range(START.year, END.year + 1))
    for _, v in vendors.iterrows():
        for role in vendor_roles[v.vendor_id]:
            for sen, sm in SENIORITY.items():
                for yi, yr in enumerate(years):
                    rate = ROLES[role][0] * sm * v.rate_multiplier * (1.03 ** yi) * rng.normal(1, .02)
                    rows.append((v.vendor_id, role, sen, round(float(rate), 2),
                                 pd.Timestamp(yr, 1, 1), pd.Timestamp(yr, 12, 31), yr))
    rate_cards = pd.DataFrame(rows, columns=["vendor_id", "role", "seniority", "hourly_rate",
                                             "effective_from", "effective_to", "year"])
    rate_cards.insert(0, "rate_card_id", [f"RC{i+1:05d}" for i in range(len(rate_cards))])
    return vendors, cc, rate_cards, vendor_roles


def calibrate_budgets(cc, timesheets, seed):
    """Set annual_budget_usd from realised spend. The first-pass budgets are drawn before any
    spend exists and ran 6 to 20x below actual cost (budget_utilization of 500% to 2000%), so
    each cost centre's budget is its last full calendar year of spend times 0.9 to 1.1.
    Uses its own RNG so every other generated table is unchanged."""
    ts = timesheets.drop_duplicates("timesheet_id")
    year = ts.week_start.dt.year.max()
    spend = ts[ts.week_start.dt.year == year].groupby("cost_center_id").cost_usd.sum()
    factor = np.random.default_rng(seed + 1000).uniform(.9, 1.1, len(cc))
    cc = cc.copy()
    cc["annual_budget_usd"] = (cc.cost_center_id.map(spend).fillna(0).values * factor).round(-3)
    return cc


def gen_workers(rng, fake, vendors, cc, vendor_roles, n_workers):
    n = n_workers
    w = pd.DataFrame({"worker_id": [f"W{i+1:05d}" for i in range(n)]})
    sizes = rng.lognormal(0, .6, len(vendors))
    w["vendor_id"] = rng.choice(vendors.vendor_id.values, n, p=sizes / sizes.sum())
    role = np.empty(n, dtype=object)
    for vid, roles in vendor_roles.items():
        m = (w.vendor_id == vid).values
        role[m] = rng.choice(roles, m.sum())
    w["role"] = role
    w["seniority"] = rng.choice(list(SENIORITY), n, p=SENIORITY_P)
    w["cost_center_id"] = rng.choice(cc.cost_center_id.values, n)

    n_pre = int(.35 * n)
    span = (END - START).days
    off = np.concatenate([-rng.integers(1, 700, n_pre), rng.integers(0, span - 30, n - n_pre)])
    rng.shuffle(off)
    w["start_date"] = snap_weekday(pd.Series(START + pd.to_timedelta(off, unit="D")))

    # attrition simulated month by month (per-vendor hazard, early-tenure boost, rising trend)
    start_d = w.start_date.values.astype("datetime64[D]")
    end_d = np.full(n, np.datetime64("NaT", "D"), dtype="datetime64[D]")
    vi = vendors.set_index("vendor_id").loc[w.vendor_id]
    base, slope = vi.base_attrition.values, vi.attr_slope.values
    for mi, m0 in enumerate(pd.date_range(START, END, freq="MS")):
        m_start = np.datetime64(m0, "D")
        m_end = np.datetime64(m0 + pd.offsets.MonthEnd(0), "D")
        alive = (start_d <= m_end) & np.isnat(end_d)
        tenure_m = (m_start - start_d).astype(int) / 30.4
        h = base * np.where(tenure_m < 6, 1.8, 1.0) * (1 + slope * mi)
        leave = alive & (rng.random(n) < h)
        lo = np.maximum(start_d, m_start)
        ndays = (m_end - lo).astype(int) + 1
        end_d[leave] = lo[leave] + rng.integers(0, ndays[leave]).astype("timedelta64[D]")
    w["end_date"] = pd.to_datetime(end_d)
    w["status"] = np.where(w.end_date.isna(), "active", "terminated")

    # PII ----------------------------------------------------------------
    first = [fake.first_name() for _ in range(n)]
    last = [fake.last_name() for _ in range(n)]
    w["full_name"] = [f"{f} {l}" for f, l in zip(first, last)]
    local = pd.Series([f"{f}.{l}".lower().replace("'", "").replace(" ", "") for f, l in zip(first, last)])
    dup = local.groupby(local).cumcount()
    local = local + np.where(dup > 0, dup.astype(str), "")
    w["email"] = (local + "@" + w.vendor_id.str.lower() + ".example.com").values
    w["phone"] = [fake.phone_number() for _ in range(n)]
    w["date_of_birth"] = pd.Timestamp("1960-01-01") + pd.to_timedelta(rng.integers(0, 14600, n), unit="D")
    w["home_city"] = [fake.city() for _ in range(n)]
    w.loc[rng.random(n) < .03, "phone"] = None
    w["part_time_factor"] = rng.choice([1.0, .75, .5], n, p=[.70, .15, .15])
    w["prod_offset"] = rng.normal(0, .04, n)
    return w


def gen_engagements(rng, w, cc):
    base = w[["worker_id", "vendor_id", "role", "seniority", "cost_center_id",
              "start_date", "end_date", "part_time_factor", "prod_offset"]].copy()
    eff_s = base.start_date.where(base.start_date > START, START)
    eff_e = base.end_date.fillna(END).clip(upper=END)
    can = ((eff_e - eff_s).dt.days > 120).values & (rng.random(len(base)) < .20)
    frac = rng.uniform(.35, .65, len(base))
    split = eff_s + pd.to_timedelta(((eff_e - eff_s).dt.days * frac).astype(int), unit="D")
    split = monday(split) + pd.Timedelta(days=7)  # snap to a Monday so weeks never overlap
    can &= (split < eff_e).values & (split > eff_s + pd.Timedelta(days=14)).values

    first = base[can].copy()
    first["end_date"] = split[can] - pd.Timedelta(days=1)
    second = base[can].copy()
    second["start_date"] = split[can]
    second["cost_center_id"] = rng.choice(cc.cost_center_id.values, can.sum())
    eng = pd.concat([base[~can], first, second]).sort_values(["worker_id", "start_date"]).reset_index(drop=True)
    eng.insert(0, "engagement_id", [f"E{i+1:06d}" for i in range(len(eng))])
    return eng


def gen_timesheets(rng, eng, rate_cards, vendors, mess, truth):
    eff_s = eng.start_date.where(eng.start_date > START, START)
    eff_e = eng.end_date.fillna(END).clip(upper=END)
    wk_s, wk_e = monday(eff_s), monday(eff_e)
    nweeks = ((wk_e - wk_s).dt.days // 7 + 1).values
    idx = np.repeat(np.arange(len(eng)), nweeks)
    offset = np.arange(nweeks.sum()) - np.repeat(np.cumsum(nweeks) - nweeks, nweeks)
    week_start = wk_s.values[idx] + (offset * 7).astype("timedelta64[D]")
    ts = eng.iloc[idx][["engagement_id", "worker_id", "vendor_id", "cost_center_id", "role",
                        "seniority", "part_time_factor", "prod_offset"]].reset_index(drop=True)
    ts["week_start"] = pd.to_datetime(week_start)
    ts["year"] = ts.week_start.dt.year

    # rate card lookup (exact year version)
    ts = ts.merge(rate_cards[["vendor_id", "role", "seniority", "year", "rate_card_id", "hourly_rate"]],
                  on=["vendor_id", "role", "seniority", "year"], how="left")
    assert ts.rate_card_id.notna().all()
    n = len(ts)

    # hours: part-time x seasonality x noise, with occasional vacation/sick weeks
    season = ts.week_start.dt.month.map(SEASON).values
    hours = 40 * ts.part_time_factor.values * season * rng.normal(1, .04, n)
    off_week = rng.random(n) < .06
    hours = np.where(off_week, hours * rng.uniform(.2, .6, n), hours)
    hours = np.clip(np.round(hours * 2) / 2, 4, None)
    spike = rng.choice(n, 60, replace=False)  # anomalies: ~2.2x hours
    hours[spike] = np.round(hours[spike] * 2.2 * 2) / 2
    truth["_anomaly_row_idx"] = spike  # replaced by ids below

    vi = vendors.set_index("vendor_id")
    prod_ratio = np.clip(vi.productive_ratio.reindex(ts.vendor_id).values + ts.prod_offset.values
                         + rng.normal(0, .05, n), .3, .98)
    ts["hours_billed"] = hours
    ts["hours_productive"] = np.round(hours * prod_ratio, 2)

    # billed rate = rate card, plus drift for planted vendors, plus tiny noise
    d_pct = vi.drift_pct.reindex(ts.vendor_id).values
    d_start = vi.drift_start.reindex(ts.vendor_id)
    months = ((ts.week_start - d_start.values).dt.days / 30.4).fillna(-1).values
    ramp = np.clip(months / 6, 0, 1)
    ts["billed_rate"] = np.round(ts.hourly_rate.values * (1 + d_pct * ramp) * rng.normal(1, .005, n), 2)
    ts["cost_usd"] = np.round(ts.hours_billed * ts.billed_rate, 2)

    ts.insert(0, "timesheet_id", [f"T{i+1:07d}" for i in range(n)])
    truth["anomalous_timesheet_ids"] = ts.timesheet_id.iloc[truth.pop("_anomaly_row_idx")].tolist()
    lag = rng.integers(1, 4, n)  # ingested 1-3 days after the week ends
    ts["ingested_at"] = ts.week_start + pd.to_timedelta(7 + lag, unit="D") + pd.to_timedelta(rng.integers(0, 86400, n), unit="s")

    out = ts[["timesheet_id", "engagement_id", "worker_id", "vendor_id", "cost_center_id", "rate_card_id",
              "week_start", "hours_billed", "hours_productive", "billed_rate", "cost_usd", "ingested_at"]].copy()

    if mess:  # data-quality problems for the DQ checks to catch
        late = rng.random(n) < .01
        out.loc[late, "ingested_at"] += pd.Timedelta(days=14)
        nulls = rng.random(n) < .002
        out.loc[nulls, "hours_productive"] = np.nan
        dups = out.sample(frac=.003, random_state=int(rng.integers(1e9)))
        out = pd.concat([out, dups]).sample(frac=1, random_state=1).reset_index(drop=True)
        truth["dq_mess"] = {"late_arrivals_rows": int(late.sum()), "null_hours_productive_rows": int(nulls.sum()),
                            "duplicate_rows": int(len(dups))}
    return out


def gen_tasks_and_logs(rng, w, n_logs):
    trows = []
    for a, (mean_min, cv, jr, sr, rw, ho, names) in ARCHETYPES.items():
        for nm in names:
            trows.append(dict(
                task_name=nm,
                department=str(rng.choice(DEPARTMENTS)),
                structured_input_pct=round(float(rng.uniform(*sr)), 2),
                judgement_score=int(rng.integers(jr[0], jr[1] + 1)),
                systems_touched=int(rng.integers(1, 4) if a in ("repetitive", "semi_structured") else rng.integers(2, 7)),
                _arch=a, _mean=mean_min * rng.lognormal(0, .2), _cv=cv * rng.uniform(.85, 1.15),
                _rework=rw * rng.uniform(.7, 1.3), _ho=ho, _pop=rng.lognormal(0, .6)))
    t = pd.DataFrame(trows)
    t.insert(0, "task_id", [f"TK{i+1:03d}" for i in range(len(t))])

    n = len(w)
    wi = rng.integers(0, n, n_logs)
    probs = np.array([ROLES[r][1] for r in w.role.values])[wi]
    arch = (rng.random(n_logs)[:, None] > probs.cumsum(1)).sum(1).clip(0, 3)
    task_idx = np.empty(n_logs, dtype=int)
    for ai, a in enumerate(ARCH_NAMES):
        m = arch == ai
        cand = np.where(t._arch.values == a)[0]
        p = t._pop.values[cand] / t._pop.values[cand].sum()
        task_idx[m] = rng.choice(cand, m.sum(), p=p)

    eff_s = w.start_date.where(w.start_date > START, START).values.astype("datetime64[D]")[wi]
    eff_e = w.end_date.fillna(END).clip(upper=END).values.astype("datetime64[D]")[wi]
    ndays = (eff_e - eff_s).astype(int) + 1
    d = pd.Series(pd.to_datetime(eff_s + (rng.random(n_logs) * ndays).astype(int).astype("timedelta64[D]")))
    d = d - pd.to_timedelta((d.dt.day_of_week - 4).clip(lower=0), unit="D")  # weekend -> Friday

    mins = np.maximum(5, np.round(lognormal_from_mean_cv(rng, t._mean.values[task_idx], t._cv.values[task_idx]))).astype(int)
    logs = pd.DataFrame({
        "worker_id": w.worker_id.values[wi],
        "task_id": t.task_id.values[task_idx],
        "log_date": d.values,
        "duration_minutes": mins,
        "rework_flag": rng.random(n_logs) < t._rework.values[task_idx],
        "handoffs": rng.poisson(t._ho.values[task_idx]),
    }).sort_values("log_date").reset_index(drop=True)
    logs.insert(0, "log_id", [f"L{i+1:07d}" for i in range(len(logs))])

    truth_tasks = dict(zip(t.task_id, t._arch))
    return t.drop(columns=[c for c in t.columns if c.startswith("_")]), logs, truth_tasks


# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "data" / "raw")
    ap.add_argument("--vendors", type=int, default=24)
    ap.add_argument("--workers", type=int, default=6000)
    ap.add_argument("--task-logs", type=int, default=120_000)
    ap.add_argument("--no-mess", action="store_true", help="skip planted data-quality problems")
    ap.add_argument("--split-daily", action="store_true",
                    help="also write timesheets/task_logs as per-day files for the incremental-load DAG")
    a = ap.parse_args()

    rng = np.random.default_rng(a.seed)
    Faker.seed(a.seed)
    fake = Faker("en_US")
    truth = {"seed": a.seed, "synthetic": True, "window": [str(START.date()), str(END.date())]}

    vendors, cc, rate_cards, vendor_roles = gen_dimensions(rng, fake, a.vendors, truth)
    workers = gen_workers(rng, fake, vendors, cc, vendor_roles, a.workers)
    eng = gen_engagements(rng, workers, cc)
    timesheets = gen_timesheets(rng, eng, rate_cards, vendors, not a.no_mess, truth)
    cc = calibrate_budgets(cc, timesheets, a.seed)
    tasks, logs, task_arch = gen_tasks_and_logs(rng, workers, a.task_logs)
    truth["task_archetypes"] = task_arch
    truth["automation_candidate_archetype"] = "repetitive"

    # trim to published columns -------------------------------------------------
    vendors_out = vendors[["vendor_id", "vendor_name", "vendor_type", "country", "contract_start"]]
    rate_cards_out = rate_cards.drop(columns=["year"])
    workers_out = workers[["worker_id", "full_name", "email", "phone", "date_of_birth", "home_city",
                           "vendor_id", "role", "seniority", "cost_center_id", "start_date", "end_date", "status"]]
    eng_out = eng[["engagement_id", "worker_id", "vendor_id", "cost_center_id", "role", "seniority",
                   "start_date", "end_date"]]

    tables = {
        "vendors": to_date_cols(vendors_out, ["contract_start"]),
        "cost_centers": cc,
        "rate_cards": to_date_cols(rate_cards_out, ["effective_from", "effective_to"]),
        "workers": to_date_cols(workers_out, ["date_of_birth", "start_date", "end_date"]),
        "engagements": to_date_cols(eng_out, ["start_date", "end_date"]),
        "timesheets": to_date_cols(timesheets, ["week_start"]),
        "tasks": tasks,
        "task_logs": to_date_cols(logs, ["log_date"]),
    }

    a.out.mkdir(parents=True, exist_ok=True)
    for name, df in tables.items():
        df.to_parquet(a.out / f"{name}.parquet", index=False)
        print(f"{name:14s} {len(df):>9,d} rows")

    if a.split_daily:
        for name, col in [("timesheets", "ingested_at"), ("task_logs", "log_date")]:
            d = a.out / f"{name}_daily"
            d.mkdir(exist_ok=True)
            day = pd.to_datetime(tables[name][col]).dt.strftime("%Y-%m-%d")
            for k, g in tables[name].groupby(day):
                g.to_parquet(d / f"{k}.parquet", index=False)
        print("wrote per-day files for timesheets (by ingested_at) and task_logs (by log_date)")

    (a.out / "_ground_truth.json").write_text(json.dumps(truth, indent=2, default=str))
    print(f"ground truth -> {a.out / '_ground_truth.json'}  (keep out of BigQuery)")

    # quick sanity summary
    ts = timesheets.drop_duplicates("timesheet_id")
    g = ts.groupby("vendor_id").agg(cost=("cost_usd", "sum"), prod=("hours_productive", "sum"))
    g["cost_per_productive_hr"] = (g.cost / g["prod"]).round(2)
    print("\ncost per productive hour: lowest 3 / highest 3 vendors")
    print(g.cost_per_productive_hr.sort_values().iloc[[0, 1, 2, -3, -2, -1]].to_string())
    print(f"\nplanted: cheap_unproductive={truth['cheap_but_unproductive_vendor']} "
          f"premium_efficient={truth['premium_but_efficient_vendor']}")


if __name__ == "__main__":
    main()
