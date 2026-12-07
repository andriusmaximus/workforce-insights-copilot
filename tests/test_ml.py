"""Offline tests for component 5 (ml/). Build a small seeded synthetic dataset with the real generator
functions, so the planted structure is what the models must recover."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ml import automation as au, drift as dr, local, run as mlrun, savings as sv
from ml.config import assumptions
from semantic import load
from semantic.validate import ddl_outputs

ROOT = Path(__file__).resolve().parent.parent
M = load()


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    import subprocess
    import sys
    out = tmp_path_factory.mktemp("wf_ml")
    subprocess.run([sys.executable, str(ROOT / "data_gen" / "generate.py"), "--out", str(out),
                    "--workers", "2500", "--task-logs", "20000", "--seed", "11"],
                   check=True, capture_output=True)
    t = local.load(out)
    truth = json.loads((out / "_ground_truth.json").read_text())
    f = local.fct_timesheet(t)
    return t, truth, f, local.vendor_weekly(f)


def test_clusters_recover_the_repetitive_archetype(data):
    t, truth, _, _ = data
    clus, info = au.cluster_tasks(local.task_features(t))
    arch = clus.task_id.map(truth["task_archetypes"])
    is_rep = arch == "repetitive"
    assert (clus.is_candidate == is_rep).all()
    assert set(clus.cluster_label[is_rep]) == {"repetitive-structured"}
    assert info["seed_stability_ari"] > 0.9


def test_candidates_are_not_forced_when_nothing_is_automatable(data):
    t, _, _, _ = data
    f = local.task_features(t).assign(structured_input_pct=0.2, judgement_score=4, avg_handoffs=2.5)
    clus, _ = au.cluster_tasks(f)
    assert not clus.is_candidate.any()                    # absolute thresholds, not relative z-scores


def test_drift_finds_planted_vendors_and_not_decoys(data):
    _, truth, _, wk = data
    d = dr.detect_drift(wk)
    planted = {x["vendor_id"] for x in truth["rate_drift_vendors"]}
    assert set(d.vendor_id) == planted
    for v in (truth["cheap_but_unproductive_vendor"], truth["premium_but_efficient_vendor"]):
        assert v not in set(d.vendor_id)


def test_small_injected_drift_is_detected_with_a_delay(data):
    _, truth, _, wk = data
    planted = {x["vendor_id"] for x in truth["rate_drift_vendors"]}
    v = next(x for x in wk.vendor_id.unique() if x not in planted)
    start = wk.week_start.max() - pd.Timedelta(weeks=40)
    w = wk.copy()
    m = (w.vendor_id == v) & (w.week_start >= start)
    w.loc[m, "rate_variance_pct"] += 0.05
    row = dr.detect_drift(w).set_index("vendor_id").loc[v]
    assert 0 <= (row.first_flag_week - start).days / 7 <= 4


def test_partial_last_week_is_not_the_as_of_week(data):
    _, _, _, wk = data
    last = wk.week_start.max()
    partial = wk.copy()
    partial.loc[partial.week_start == last, "active_workers"] = 1
    assert dr.complete_weeks(partial).week_start.max() < last


def test_anomaly_detector_has_high_precision_and_no_worker_id(data):
    _, truth, f, _ = data
    an = dr.detect_anomalies(f)
    got, tr = set(an.timesheet_id), set(truth["anomalous_timesheet_ids"])
    assert "worker_id" not in an.columns
    assert len(got & tr) / max(len(got), 1) >= 0.95 and len(got & tr) / len(tr) >= 0.7


def test_forecast_is_future_only_and_beats_naive(data):
    _, _, _, wk = data
    fc = dr.forecast_hours(wk)
    assert fc.forecast_week.min() > dr.complete_weeks(wk).week_start.max()
    assert fc.groupby("vendor_id").size().eq(13).all()
    bt = dr.backtest(wk)
    assert bt["mape_model"] < bt["mape_naive"] and bt["ratio_p10"] < 1 < bt["ratio_p90"]


def test_savings_scenarios_are_ordered_and_use_timesheet_hours(data):
    t, _, f, wk = data
    clus, _ = au.cluster_tasks(local.task_features(t))
    rs = local.role_task_share(t)
    ra = au.role_automation(rs, clus)
    as_of = dr.complete_weeks(wk).week_start.max()
    billed = local.billed_13w(f, as_of)
    s = sv.automation_savings(ra, rs, clus, billed, as_of)
    assert len(s) and (s.monthly_savings_usd_low <= s.monthly_savings_usd_base).all()
    assert (s.monthly_savings_usd_base <= s.monthly_savings_usd_high).all()
    # volume comes from billed hours, not task-log hours: doubling billed hours doubles base savings
    s2 = sv.automation_savings(ra, rs, clus, billed.assign(billed_hours_13w=billed.billed_hours_13w * 2,
                                                         billed_cost_13w=billed.billed_cost_13w * 2), as_of)
    assert np.allclose(s2.monthly_savings_usd_base.sum(), 2 * s.monthly_savings_usd_base.sum(), rtol=1e-3)
    assert (s.payback_months_base > 0).all()


def test_savings_are_zero_without_candidates(data):
    t, _, f, wk = data
    clus, _ = au.cluster_tasks(local.task_features(t))
    clus = clus.assign(is_candidate=False)
    rs = local.role_task_share(t)
    as_of = dr.complete_weeks(wk).week_start.max()
    s = sv.automation_savings(au.role_automation(rs, clus), rs, clus, local.billed_13w(f, as_of), as_of)
    assert s.empty


def test_assumptions_come_from_yaml():
    a = assumptions()["automation"]
    assert a["automatable_fraction"]["low"] < a["automatable_fraction"]["base"] < a["automatable_fraction"]["high"]


def test_outputs_match_ddl_and_semantic_entities(data):
    t, _, f, wk = data
    inp = mlrun.Inputs(local.task_features(t), local.role_task_share(t), wk,
                       lambda as_of: local.billed_13w(f, as_of), lambda: f)
    out, info = mlrun.compute(inp)
    assert set(out) == set(mlrun.TABLES)
    for name, df in out.items():
        assert list(df.columns) == list(ddl_outputs(ROOT, name)), name     # INSERT ... SELECT * is order-sensitive
        assert list(df.columns) == list(M.entities[name].columns), name
    assert (out["ml_spend_forecast"].forecast_week > pd.to_datetime(info["as_of_week"]).date()).all()


def test_vendor_manager_cannot_reach_role_or_cluster_tables_but_can_reach_drift():
    for t in ("ml_task_clusters", "ml_role_automation", "ml_automation_savings"):
        assert not M.entity_allowed("vendor_manager", t)
    for t in ("ml_vendor_drift", "ml_spend_forecast", "ml_drift_recovery", "ml_anomalies"):
        assert M.entity_allowed("vendor_manager", t)


def test_anomaly_table_has_no_worker_identity():
    assert "worker_id" not in M.entities["ml_anomalies"].columns
    assert "worker_id" not in (ROOT / "sql" / "ddl" / "ml.sql").read_text().split("ml_anomalies")[1]


def test_drift_joins_are_declared():
    names = {j.name for j in M.joins}
    assert {"drift_to_recovery", "drift_to_forecast"} <= names


def test_dollar_columns_derived_from_billed_rate_are_confidential():
    cols = M.entities["ml_automation_savings"].columns
    for c in ("monthly_savings_usd_low", "monthly_savings_usd_base", "monthly_savings_usd_high", "payback_months_base"):
        assert cols[c].sensitivity == "confidential" and cols[c].mask == "block"


def test_write_path_never_replaces_the_live_table():
    src = (ROOT / "ml" / "run.py").read_text()
    assert "refresh_sql" in src and "WRITE_TRUNCATE" not in src
    assert "CREATE OR REPLACE TABLE `{{curated}}.{build}`" in src and "CREATE OR REPLACE TABLE `{{curated}}.{name}`" not in src
