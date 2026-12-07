"""Offline tests for the data-layer enforcement plan: who may read which table, column and row."""
import dataclasses

import pytest

from pipeline.config import Config
from semantic import load
from semantic.enforce import plan, member
from semantic.model import Taxonomy
from semantic.validate import validate_enforcement

M = load()
CFG = Config(project="test-proj", prefix="t_")
ADMIN = "user:dev@example.com"
P = plan(M, CFG, ["V001", "V002"], [ADMIN])
CUR = "test-proj.t_curated"


def sa(name):
    return member(name, "test-proj")


def test_policy_file_is_enforceable():
    assert validate_enforcement(M) == []


def test_every_role_has_its_own_principal_and_scoped_role_gets_one_per_vendor():
    assert M.roles["exec"].principal_for(None) == "nl2sql-exec"
    assert M.roles["vendor_manager"].principal_for("V001") == "nl2sql-vm-v001"
    assert len(P.reader_members) == 4          # exec, analyst, two vendor managers


@pytest.mark.parametrize("bad", [None, "", "v001", "V1", "V001'; DROP", "V001 OR 1=1", "../V001"])
def test_scope_must_match_the_vendor_id_pattern(bad):
    with pytest.raises(ValueError):
        M.roles["vendor_manager"].principal_for(bad)
    with pytest.raises(ValueError):
        plan(M, CFG, [bad or ""], [ADMIN])


def test_admins_are_required():
    with pytest.raises(ValueError, match="admin"):
        plan(M, CFG, ["V001"], [])


def test_tag_readers_follow_the_sensitivity_ceiling():
    conf = {m for t, m in P.tag_grants if t == "confidential"}
    pseu = {m for t, m in P.tag_grants if t == "pseudonymous"}
    assert conf == {sa("nl2sql-exec"), sa("nl2sql-analyst"), ADMIN}
    assert pseu == {sa("nl2sql-analyst"), ADMIN}            # exec cannot read worker_id, as in guardrails
    assert not any(sa("nl2sql-vm-v001") == m for _, m in P.tag_grants)


def test_sensitive_columns_get_the_right_tag():
    assert P.column_tags[(f"{CUR}.fct_timesheet", "worker_id")] == "pseudonymous"
    assert P.column_tags[(f"{CUR}.fct_timesheet", "cost_usd")] == "confidential"
    assert P.column_tags[(f"{CUR}.mart_cost_center_monthly", "monthly_budget_usd")] == "confidential"
    assert (f"{CUR}.mart_vendor_weekly", "cost_usd") not in P.column_tags   # internal there


def test_every_column_the_guardrails_hide_is_tagged_or_table_denied():
    """For each role, a column the model hides must be untouchable in BigQuery: tagged and not granted,
    or in a table the role has no grant on."""
    for rn, r in M.roles.items():
        scopes = [None] if not r.row_scope_dimension else ["V001"]
        mem = sa(r.principal_for(scopes[0]))
        for en, e in M.entities.items():
            table = f"{CUR}.{en}"
            visible = set(M.column_access(rn, en))
            if (table, mem) not in P.table_grants:
                assert not visible
                continue
            for c in e.columns.values():
                if c.name in visible:
                    continue
                tag = P.column_tags.get((table, c.name))
                assert tag and (tag, mem) not in P.tag_grants, f"{rn} can read hidden {en}.{c.name}"


# Every entity with a vendor_id column (incl. the component-5 ML tables that are per vendor).
VENDOR_TABLES = {"fct_timesheet", "mart_vendor_weekly", "mart_attrition_monthly",
                 "ml_vendor_drift", "ml_spend_forecast", "ml_drift_recovery", "ml_anomalies"}


def test_vendor_manager_only_gets_tables_with_a_vendor_column():
    vm = sa("nl2sql-vm-v001")
    granted = {t.rsplit(".", 1)[-1] for t, m in P.table_grants if m == vm}
    assert granted == VENDOR_TABLES


def test_row_policies_filter_each_vendor_identity_to_its_own_rows():
    by_table = {}
    for rp in P.row_policies:
        by_table.setdefault(rp.table, []).append(rp)
    assert set(by_table) == {f"{CUR}.{t}" for t in VENDOR_TABLES}
    for rps in by_table.values():
        wide = [r for r in rps if r.filter == "TRUE"]
        assert len(wide) == 1 and set(wide[0].grantees) == {sa("nl2sql-exec"), sa("nl2sql-analyst"), ADMIN}
        mine = {r.grantees: r.filter for r in rps if r.filter != "TRUE"}
        assert mine == {(sa("nl2sql-vm-v001"),): "vendor_id = 'V001'", (sa("nl2sql-vm-v002"),): "vendor_id = 'V002'"}
        assert len({r.name for r in rps}) == len(rps)


def test_unscoped_tables_have_no_row_policy_and_no_vendor_access():
    tables = {rp.table.rsplit(".", 1)[-1] for rp in P.row_policies}
    assert "mart_task_features" not in tables
    for t in ("ml_task_clusters", "ml_role_automation", "ml_automation_savings"):   # no vendor_id: denied
        assert t not in tables
        assert (f"{CUR}.{t}", sa("nl2sql-vm-v001")) not in P.table_grants
        assert (f"{CUR}.{t}", sa("nl2sql-analyst")) in P.table_grants
    assert (f"{CUR}.mart_task_features", sa("nl2sql-vm-v001")) not in P.table_grants
    assert (f"{CUR}.mart_task_features", sa("nl2sql-analyst")) in P.table_grants


def test_statements_are_idempotent_and_grant_per_table_only():
    sql = P.statements()
    assert not any("DROP" in s for s in sql)                  # never a window with no policies on a table
    assert all(s.startswith(("CREATE OR REPLACE ROW ACCESS POLICY", "GRANT")) for s in sql)
    assert any("GRANT TO" in s and "vendor_id = 'V001'" in s for s in sql)
    grants = [s for s in sql if s.startswith("GRANT")]
    assert grants and all(" ON TABLE `" in s for s in grants)
    assert not any("DATASET" in s.upper() or "SCHEMA" in s.upper() for s in grants)


def test_reader_principals_have_no_grants_on_the_pii_boundary():
    assert P.boundary_datasets == ("test-proj.t_raw", "test-proj.t_staging", "test-proj.t_ops")
    for table, _ in P.table_grants:
        assert not any(table.startswith(d + ".") for d in P.boundary_datasets)


def test_validator_flags_missing_principal_untagged_sensitive_column_and_shared_principal():
    r = M.roles
    bad = dataclasses.replace(M, roles={**r, "analyst": dataclasses.replace(r["analyst"], principal=None)})
    assert any("no principal" in e for e in validate_enforcement(bad))
    bad = dataclasses.replace(M, taxonomy=Taxonomy("x", ("pseudonymous",)))
    assert any("no policy tag" in e for e in validate_enforcement(bad))
    bad = dataclasses.replace(M, roles={**r, "analyst": dataclasses.replace(r["analyst"], principal="nl2sql-exec")})
    assert any("share principal" in e for e in validate_enforcement(bad))


# ---- drift detection (pure comparison of plan vs live state) -------------------------------------
from semantic.enforce import LiveState, drift       # noqa: E402


def live_matching(p):
    return LiveState(
        tag_readers={t: {m for tt, m in p.tag_grants if tt == t} for t in p.tags},
        column_tags=dict(p.column_tags),
        row_policies={t: {r.name for r in p.row_policies if r.table == t} for t in {r.table for r in p.row_policies}},
        table_viewers={t: p.principals_for(t) for t in {t for t, _ in p.table_grants}})


def test_no_drift_when_live_matches_plan():
    assert drift(P, live_matching(P)) == []


def test_drift_detects_a_rebuilt_table_that_lost_its_policies_and_tags():
    live = live_matching(P)
    live.row_policies[f"{CUR}.fct_timesheet"] = set()                    # what CREATE OR REPLACE does
    del live.column_tags[(f"{CUR}.fct_timesheet", "cost_usd")]
    out = drift(P, live)
    assert any("fct_timesheet: missing row policies" in d for d in out)
    assert any("fct_timesheet.cost_usd not tagged confidential" in d for d in out)


def test_drift_detects_extra_viewer_extra_tag_reader_and_pii_boundary_leak():
    live = live_matching(P)
    live.table_viewers[f"{CUR}.mart_task_features"] = live.table_viewers[f"{CUR}.mart_task_features"] | {sa("nl2sql-vm-v001")}
    live.tag_readers["pseudonymous"] = live.tag_readers["pseudonymous"] | {sa("nl2sql-exec")}
    live.dataset_members["test-proj.t_staging"] = {sa("nl2sql-analyst")}
    live.dataset_members["test-proj.t_curated"] = {"projectReaders", sa("nl2sql-reader")}
    live.data_vendors = {"V001", "V002", "V003"}
    out = drift(P, live)
    assert any("t_curated has dataset-level access" in d and "projectReaders" in d for d in out)
    assert any("vendors in the data without an identity: ['V003']" in d for d in out)
    assert any("mart_task_features: viewers differ" in d for d in out)
    assert any("tag pseudonymous readers differ" in d for d in out)
    assert any("t_staging has dataset-level access" in d for d in out)


def test_drift_detects_missing_taxonomy():
    live = live_matching(P)
    live.tag_readers.pop("confidential")
    assert any("policy tag confidential missing" in d for d in drift(P, live))


def test_owner_and_user_entries_on_datasets_are_not_flagged():
    live = live_matching(P)
    live.dataset_members["test-proj.t_curated"] = {"user:dev@example.com", "projectOwners", ADMIN}
    live.data_vendors = {"V001", "V002"}
    assert drift(P, live) == []
