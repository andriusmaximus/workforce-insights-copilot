"""Local validation of the models against the generator's planted ground truth.

    python -m ml.validate --data-dir data/raw      # needs data/raw/_ground_truth.json (from data_gen/generate.py)

Ground truth is read from local files only: never loaded into BigQuery, never shown to the agent, and only
AGGREGATE metrics are written (docs/ml/results.md). Planted effects are large relative to noise, so these are
sanity checks that the pipeline recovers what was planted, not evidence of real-world accuracy."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score

from . import automation as au, drift as dr, local, savings as sv


def validate_clusters(t, truth):
    clus, info = au.cluster_tasks(local.task_features(t))
    arch = clus.task_id.map(truth["task_archetypes"])
    target = truth["automation_candidate_archetype"]
    is_t = arch == target
    tp = int((clus.is_candidate & is_t).sum())
    return {**info, "ari_vs_archetypes": round(float(adjusted_rand_score(arch, clus.cluster_id)), 4),
            "candidate_precision": round(tp / max(int(clus.is_candidate.sum()), 1), 4),
            "candidate_recall": round(tp / max(int(is_t.sum()), 1), 4)}, clus


def _inject(weekly: pd.DataFrame, vendor: str, pct: float, start) -> pd.DataFrame:
    w = weekly.copy()
    m = (w.vendor_id == vendor) & (w.week_start >= pd.Timestamp(start))
    w.loc[m, "rate_variance_pct"] = w.loc[m, "rate_variance_pct"].fillna(0) + pct
    return w


def validate_drift(weekly, truth, fct):
    planted = {d["vendor_id"]: pd.Timestamp(d["drift_start"]) for d in truth["rate_drift_vendors"]}
    d = dr.detect_drift(weekly)
    flagged = set(d.vendor_id)
    delays = {v: int((pd.Timestamp(r.first_flag_week) - planted[v]).days / 7)
              for v, r in d.set_index("vendor_id").iterrows() if v in planted}
    out = {"planted_found": len(flagged & set(planted)), "planted_total": len(planted),
           "false_positives": len(flagged - set(planted)), "flag_delay_weeks": delays,
           "decoys_flagged": [v for v in (truth["cheap_but_unproductive_vendor"],
                                          truth["premium_but_efficient_vendor"]) if v in flagged]}
    # sensitivity: inject small drift into clean vendors and report detection + delay
    clean = [v for v in weekly.vendor_id.unique() if v not in planted][:6]
    start = pd.Timestamp(weekly.week_start.max()) - pd.Timedelta(weeks=40)
    sens = {}
    for pct in (0.01, 0.02, 0.03, 0.05):
        hits, dls = 0, []
        for v in clean:
            r = dr.detect_drift(_inject(weekly, v, pct, start))
            row = r[r.vendor_id == v]
            if len(row):
                hits += 1
                dls.append(int((pd.Timestamp(row.first_flag_week.iloc[0]) - start).days / 7))
        sens[f"{pct:.0%}"] = {"detected": f"{hits}/{len(clean)}",
                              "median_delay_weeks": float(np.median(dls)) if dls else None}
    out["injected_drift"] = sens
    an = dr.detect_anomalies(fct)
    got, tr = set(an.timesheet_id), set(truth["anomalous_timesheet_ids"])
    out["anomaly"] = {"flagged": len(got), "precision": round(len(got & tr) / max(len(got), 1), 4),
                      "recall": round(len(got & tr) / len(tr), 4)}
    return out


def run(data_dir: Path) -> dict:
    t = local.load(data_dir)
    truth = json.loads((Path(data_dir) / "_ground_truth.json").read_text())
    f = local.fct_timesheet(t)
    wk = local.vendor_weekly(f)
    cl, clus = validate_clusters(t, truth)
    bt = dr.backtest(wk)
    as_of = dr.complete_weeks(wk).week_start.max()
    rs = local.role_task_share(t)
    s = sv.automation_savings(au.role_automation(rs, clus), rs, clus, local.billed_13w(f, as_of), as_of)
    return {"clusters": cl, "drift": validate_drift(wk, truth, f), "forecast_backtest": bt,
            "savings_monthly_usd": {k: round(float(s[f"monthly_savings_usd_{k}"].sum()), 2)
                                    for k in ("low", "base", "high")}}


def to_markdown(r: dict) -> str:
    return ("# ML validation (synthetic data, aggregate metrics only)\n\n"
            "Planted effects are large relative to noise: these are sanity checks, not real-world accuracy.\n\n"
            f"```json\n{json.dumps(r, indent=2, default=str)}\n```\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent.parent / "data" / "raw")
    ap.add_argument("--write-docs", action="store_true", help="write docs/ml/results.md")
    a = ap.parse_args()
    r = run(a.data_dir)
    print(json.dumps(r, indent=2, default=str))
    if a.write_docs:
        p = Path(__file__).resolve().parent.parent / "docs" / "ml" / "results.md"
        p.write_text(to_markdown(r))
        print(f"wrote {p}")


if __name__ == "__main__":
    main()
