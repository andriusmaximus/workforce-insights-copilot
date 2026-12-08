"""Budgets must be on the same scale as spend (budget_utilization was 500%-2000% before)."""
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def raw(tmp_path_factory):
    out = tmp_path_factory.mktemp("wf_budget")
    subprocess.run([sys.executable, str(ROOT / "data_gen" / "generate.py"), "--out", str(out),
                    "--workers", "1500", "--task-logs", "2000", "--seed", "5"],
                   check=True, capture_output=True)
    return (pd.read_parquet(out / "timesheets.parquet").drop_duplicates("timesheet_id"),
            pd.read_parquet(out / "cost_centers.parquet"))


def test_monthly_budget_utilization_is_plausible(raw):
    ts, cc = raw
    ts = ts.assign(m=pd.to_datetime(ts.week_start).dt.to_period("M"))
    g = ts.groupby(["cost_center_id", "m"]).cost_usd.sum().reset_index().merge(cc, on="cost_center_id")
    util = g.cost_usd / (g.annual_budget_usd / 12)
    assert util.median() == pytest.approx(1.0, abs=0.35)
    assert util.max() < 3          # was 9 to 30


def test_budget_calibration_is_deterministic_and_leaves_other_tables_alone(tmp_path):
    import numpy as np
    sys.path.insert(0, str(ROOT / "data_gen"))
    import generate as g
    cc = pd.DataFrame({"cost_center_id": ["A", "B"], "annual_budget_usd": [1.0, 2.0]})
    ts = pd.DataFrame({"timesheet_id": ["1", "2", "2"], "cost_center_id": ["A", "B", "B"],
                       "week_start": pd.to_datetime(["2025-03-03"] * 3), "cost_usd": [1e6, 2e6, 2e6]})
    a, b = g.calibrate_budgets(cc, ts, 1), g.calibrate_budgets(cc, ts, 1)
    assert a.equals(b)
    assert a.annual_budget_usd.between(.9e6, 1.1e6)[0] and a.annual_budget_usd.between(1.8e6, 2.2e6)[1]
    assert cc.annual_budget_usd.tolist() == [1.0, 2.0]           # input not mutated
