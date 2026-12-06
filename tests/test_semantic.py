"""Offline tests for the semantic layer (no BigQuery)."""
import dataclasses
from pathlib import Path

import pytest

from pipeline.config import Config
from semantic import compile_metric, load
from semantic.model import AmbiguousTerm, expand_tokens
from semantic.validate import validate

M = load()
CFG = Config(project="proj", prefix="t_")


def test_layer_is_consistent():
    assert validate(M) == []


def test_validator_catches_drift_and_leaks():
    bad = dataclasses.replace(M.metrics["cost_per_productive_hour"], numerator="cost_usd")
    errs = validate(dataclasses.replace(M, metrics={**M.metrics, bad.name: bad}))
    assert any("drifted" in e for e in errs)

    ent = M.entities["mart_vendor_weekly"]
    leaked = dict(ent.columns, email=dataclasses.replace(ent.columns["vendor_id"], name="email"))
    errs = validate(dataclasses.replace(
        M, entities={**M.entities, ent.name: dataclasses.replace(ent, columns=leaked)}))
    assert any("PII" in e for e in errs)


def test_ratio_metrics_roll_up_as_ratio_of_sums_not_avg():
    sql = compile_metric(M, "cost_per_productive_hour", ["vendor"]).sql
    assert "SAFE_DIVIDE(SUM(cost_usd_complete), SUM(hours_productive))" in sql
    assert "AVG" not in sql and "GROUP BY vendor_id" in sql


def test_native_metrics_only_at_native_grain():
    with pytest.raises(ValueError, match="native grain"):
        compile_metric(M, "rank_cpph_13w", ["vendor"])
    sql = compile_metric(M, "rank_cpph_13w", ["vendor", "week"]).sql
    assert "SUM(" not in sql and "rank_cpph_13w AS rank_cpph_13w" in sql


def test_default_window_filters_and_params():
    c = compile_metric(M, "cost_per_productive_hour", ["vendor"], filters={"vendor": ["V1", "V2"]},
                       order="desc", limit=3, tokens=CFG.tokens())
    assert "INTERVAL 12 WEEK" in c.sql and "`proj.t_curated.mart_vendor_weekly`" in c.sql
    assert "vendor_id IN UNNEST(@f0)" in c.sql and c.params == {"f0": ["V1", "V2"]}
    assert "{" not in c.sql
    assert "WHERE" not in compile_metric(M, "cost_per_productive_hour", time_window="all").sql


def test_unavailable_dimension_rejected():
    with pytest.raises(ValueError):
        compile_metric(M, "retention_rate", ["vendor"])
    with pytest.raises(ValueError, match="not available on"):
        compile_metric(M, "retention_rate", ["worker_role"])


def test_role_dimension_uses_row_level_variant_with_same_definition():
    sql = compile_metric(M, "cost_per_productive_hour", ["worker_role"]).sql
    assert "`{curated}.fct_timesheet`" in sql
    assert "SUM(IF(is_complete, cost_usd, 0))" in sql and "SUM(IF(is_complete, hours_productive, 0))" in sql
    # mart dimensions still use the mart
    assert "mart_vendor_weekly" in compile_metric(M, "cost_per_productive_hour", ["vendor"]).sql
    # a mix no single entity carries is rejected, not silently dropped
    with pytest.raises(ValueError):
        compile_metric(M, "cost_per_productive_hour", ["worker_role", "vendor_name"])


def test_synonyms_and_ambiguity():
    assert M.metric("utilization").name == "vendor_utilization"
    assert M.metric("Cost per productive hour").name == "cost_per_productive_hour"
    assert M.metric("spend vs budget").name == "budget_utilization"
    with pytest.raises(KeyError):
        M.metric("nonsense")
    amb = dataclasses.replace(M.metrics["hires"], synonyms=("terminations",))
    with pytest.raises(AmbiguousTerm):
        dataclasses.replace(M, metrics={**M.metrics, "hires": amb}).metric("terminations")


def test_pii_not_in_curated_and_no_role_sees_it():
    pii = {c for cols in M.restricted.values() for c in cols}
    assert pii == {"full_name", "email", "phone", "date_of_birth", "home_city"}
    for e in M.entities.values():
        assert not pii & set(e.columns)


def test_role_policies():
    # vendor_manager is row-scoped by vendor: denied entities without a vendor column.
    for en in ("mart_tenure_cohorts", "mart_cost_center_monthly", "mart_task_features"):
        assert M.visible_columns("vendor_manager", en) == []
    vm = M.column_access("vendor_manager", "fct_timesheet")
    assert "cost_usd" not in vm and vm["worker_id"] == "hash" and vm["vendor_id"] == "plain"
    assert "cost_usd" in M.visible_columns("exec", "fct_timesheet")
    assert M.column_access("exec", "fct_timesheet")["worker_id"] == "hash"
    assert M.column_access("analyst", "fct_timesheet")["worker_id"] == "plain"


def test_context_has_definitions_and_bypass_does_not():
    ctx = M.context(["cost_per_productive_hour"])
    assert "SAFE_DIVIDE(SUM(cost_usd_complete)" in ctx and "Rollup: ratio_of_sums" in ctx
    bare = M.context(["cost_per_productive_hour"], bypass=True)
    assert "SAFE_DIVIDE" not in bare and "cost_usd_complete" in bare


def test_examples_compile_with_tokens():
    for x in M.examples:
        c = compile_metric(M, x.metric, x.group_by, order=x.order, limit=x.limit, tokens=CFG.tokens())
        assert "{" not in c.sql and c.sql.startswith("SELECT")


def test_token_expansion_and_env_path(monkeypatch, tmp_path):
    assert expand_tokens("`{curated}.x` {unknown}", CFG.tokens()) == "`proj.t_curated.x` {unknown}"
    monkeypatch.setenv("WF_SEMANTIC_PATH", str(Path(__file__).resolve().parent.parent / "semantic"))
    assert load().metrics.keys() == M.metrics.keys()


def test_publish_statements():
    from semantic.publish import description_statements
    stmts = description_statements(M, CFG.tokens())
    assert len(stmts) == 2 * len(M.entities)      # table options + one batched column ALTER each
    assert all(s.endswith(";") and "{" not in s for s in stmts)
    assert any("ALTER COLUMN worker_id" in s and "pseudonymous" in s for s in stmts)
