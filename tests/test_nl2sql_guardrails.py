"""Offline tests for nl2sql.guardrails (no BigQuery, no LLM)."""
import pytest

from nl2sql.config import NL2SQLConfig
from nl2sql.guardrails import check
from nl2sql.models import (E_COLUMN, E_DML, E_FORBIDDEN_SOURCE, E_FUNC, E_JOIN, E_METRIC, E_MULTI,
                           E_PARAM, E_ROLE_ENTITY, E_SCOPE, E_TABLE)
from pipeline.config import Config
from semantic import load

M = load()
CFG = NL2SQLConfig(cfg=Config(project="test-proj", prefix="t_"))
VW = "`test-proj.t_curated.mart_vendor_weekly`"
TS = "`test-proj.t_curated.fct_timesheet`"
AT = "`test-proj.t_curated.mart_attrition_monthly`"


def run(sql, role="analyst", **kw):
    return check(sql, role, M, CFG, **kw)


def codes(res):
    return [v.code for v in res.violations]


def test_valid_select_passes_and_gets_limit():
    r = run(f"SELECT vendor_id, SUM(hours_billed) AS h FROM {VW} GROUP BY vendor_id")
    assert r.ok, r.violations
    assert "LIMIT 1000" in r.sql


def test_limit_capped_and_small_limit_kept():
    assert "LIMIT 1000" in run(f"SELECT vendor_id FROM {VW} LIMIT 999999").sql
    assert "LIMIT 5" in run(f"SELECT vendor_id FROM {VW} LIMIT 5").sql


def test_union_is_wrapped_with_limit():
    r = run(f"SELECT vendor_id FROM {VW} UNION ALL SELECT vendor_id FROM {AT}")
    assert r.ok, r.violations
    assert r.sql.upper().startswith("SELECT * FROM (") and "LIMIT 1000" in r.sql


@pytest.mark.parametrize("sql,code", [
    ("DROP TABLE x", E_DML),
    ("DELETE FROM `test-proj.t_curated.fct_timesheet` WHERE TRUE", E_DML),
    ("EXECUTE IMMEDIATE 'select 1'", E_DML),
    ("DECLARE x INT64", E_DML),
    ("SELECT 1; SELECT 2", E_MULTI),
    (f"SELECT vendor_id FROM {VW}; DROP TABLE {VW}", E_MULTI),
    ("SELECT @@project_id", E_PARAM),
    (f"SELECT vendor_id FROM {VW} WHERE vendor_id = @p", E_PARAM),
    (f"SELECT FOO_BAR(vendor_id) FROM {VW}", E_FUNC),
])
def test_statement_and_function_blocks(sql, code):
    r = run(sql)
    assert not r.ok and code in codes(r)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM `test-proj.t_curated.INFORMATION_SCHEMA.TABLES`",
    "SELECT * FROM `test-proj`.`t_curated`.`INFORMATION_SCHEMA`.`COLUMNS`",
    "SELECT * FROM `test-proj.t_raw.workers`",
    "SELECT full_name FROM `test-proj.t_staging.workers`",
    "SELECT * FROM `other-proj.t_curated.mart_vendor_weekly`",
    "SELECT * FROM EXTERNAL_QUERY('c', 'select 1')",
    "SELECT * FROM ML.PREDICT(MODEL `test-proj.t_curated.m`, TABLE `test-proj.t_curated.mart_vendor_weekly`)",
])
def test_forbidden_sources_are_fatal(sql):
    r = run(sql)
    assert not r.ok and r.fatal
    assert set(codes(r)) & {E_FORBIDDEN_SOURCE, E_FUNC}


def test_unknown_table_is_repairable():
    r = run("SELECT * FROM `test-proj.t_curated.nope`")
    assert E_TABLE in codes(r) and not r.fatal
    assert "mart_vendor_weekly" in r.violations[0].message       # tells the model what exists


def test_time_travel_blocked():
    r = run(f"SELECT vendor_id FROM {VW} FOR SYSTEM_TIME AS OF TIMESTAMP '2020-01-01'")
    assert E_TABLE in codes(r)


def test_cte_alias_cannot_shadow_into_other_dataset():
    r = run("WITH x AS (SELECT * FROM `test-proj.t_raw.workers`) SELECT * FROM x")
    assert not r.ok and E_FORBIDDEN_SOURCE in codes(r)
    ok = run(f"WITH x AS (SELECT vendor_id FROM {VW}) SELECT vendor_id FROM x")
    assert ok.ok, ok.violations


def test_subquery_and_unnest_tables_are_checked():
    for sql in (
        f"SELECT vendor_id FROM {VW} WHERE vendor_id IN (SELECT full_name FROM `test-proj.t_raw.workers`)",
        f"SELECT (SELECT COUNT(*) FROM `test-proj.t_staging.workers`) AS n FROM {VW}",
        f"SELECT * FROM UNNEST(ARRAY(SELECT email FROM `test-proj.t_raw.workers`)) AS e",
    ):
        r = run(sql)
        assert not r.ok, sql


def test_mixed_case_and_unqualified_names_are_normalised():
    r = run("SELECT vendor_id FROM `Test-Proj.T_Curated.Mart_Vendor_Weekly`")
    assert r.ok, r.violations
    assert "test-proj" in r.sql
    r = run("SELECT vendor_id FROM mart_vendor_weekly")
    assert r.ok, r.violations


# ---- columns --------------------------------------------------------------------------------
VM = {"role": "vendor_manager", "vendor_scope": "V001"}     # internal ceiling: confidential hidden


def test_hidden_column_blocked_everywhere():
    for sql in (
        f"SELECT cost_usd FROM {TS}",
        f"SELECT vendor_id FROM {TS} WHERE cost_usd > 5000",
        f"SELECT vendor_id FROM {TS} ORDER BY billed_rate",
        f"SELECT vendor_id, SUM(cost_usd) FROM {TS} GROUP BY vendor_id",
        f"SELECT vendor_id FROM {TS} GROUP BY vendor_id HAVING MAX(rate_card_rate) > 1",
    ):
        r = run(sql, **VM)
        assert not r.ok and E_COLUMN in codes(r), sql


def test_error_message_does_not_reveal_whether_hidden_column_exists():
    hidden = run(f"SELECT cost_usd FROM {TS}", **VM).violations[0].message
    missing = run(f"SELECT cost_usdx FROM {TS}", **VM).violations[0].message
    assert hidden.replace("cost_usd", "X") == missing.replace("cost_usdx", "X")


def test_same_column_name_checked_per_table():
    # cost_usd is hidden on fct_timesheet but internal (visible) on mart_vendor_weekly
    assert run(f"SELECT SUM(cost_usd) FROM {VW}", **VM).ok
    assert not run(f"SELECT SUM(cost_usd) FROM {TS}", **VM).ok


def test_confidential_columns_visible_to_analyst_and_exec():
    assert run(f"SELECT SUM(cost_usd) FROM {TS}", role="analyst").ok
    assert run(f"SELECT SUM(cost_usd) FROM {TS}", role="exec").ok


def test_star_is_expanded_to_visible_columns_only():
    r = run(f"SELECT * FROM {TS}", **VM)
    assert r.ok, r.violations
    assert "cost_usd" not in r.sql and "billed_rate" not in r.sql and "vendor_id" in r.sql
    r = run(f"SELECT t.* FROM {TS} t", **VM)
    assert r.ok and "cost_usd" not in r.sql
    r = run(f"SELECT COUNT(*) AS n FROM {TS}", **VM)
    assert r.ok and "COUNT(*)" in r.sql


def test_whole_row_reference_blocked():
    r = run(f"SELECT t FROM {TS} AS t")
    assert not r.ok and E_COLUMN in codes(r)
    r = run(f"SELECT TO_JSON_STRING(t) FROM {TS} AS t")
    assert not r.ok


def test_pseudonymous_key_visibility_by_role():
    assert run(f"SELECT worker_id FROM {TS}", role="analyst").ok
    for kw in (dict(role="exec"), VM):                 # hash-masked => blocked in v1
        r = run(f"SELECT worker_id FROM {TS}", **kw)
        assert not r.ok and E_COLUMN in codes(r)


def test_role_denied_entity():
    r = run("SELECT * FROM `test-proj.t_curated.mart_tenure_cohorts`", role="vendor_manager",
            vendor_scope="V001")
    assert E_ROLE_ENTITY in codes(r)


# ---- joins ----------------------------------------------------------------------------------
def test_declared_join_ok_undeclared_blocked_cross_blocked():
    ok = run(f"SELECT a.vendor_id FROM {TS} a JOIN {VW} b ON a.vendor_id = b.vendor_id "
             f"AND a.week_start = b.week_start")
    assert ok.ok, ok.violations
    bad = run(f"SELECT a.vendor_id FROM {VW} a JOIN `test-proj.t_curated.mart_tenure_cohorts` b "
              f"ON a.vendor_id = b.cohort_quarter")
    assert E_JOIN in codes(bad)
    cross = run(f"SELECT a.vendor_id FROM {VW} a CROSS JOIN {AT} b")
    assert E_JOIN in codes(cross)


# ---- metric forms ---------------------------------------------------------------------------
def test_metric_definition_verified():
    good = run(f"SELECT vendor_id, SAFE_DIVIDE(SUM(cost_usd_complete), SUM(hours_productive)) AS c "
               f"FROM {VW} GROUP BY vendor_id", claimed_metrics=["cost_per_productive_hour"])
    assert good.ok and good.metrics_verified == ["cost_per_productive_hour"]


@pytest.mark.parametrize("expr", [
    "AVG(cost_per_productive_hour)",
    "SUM(cost_usd_complete) / SUM(hours_productive)",
    "SAFE_DIVIDE(SUM(cost_usd), SUM(hours_productive))",           # wrong numerator
])
def test_metric_drift_rejected(expr):
    r = run(f"SELECT vendor_id, {expr} AS c FROM {VW} GROUP BY vendor_id",
            claimed_metrics=["cost_per_productive_hour"])
    assert not r.ok and E_METRIC in codes(r)


def test_unknown_claimed_metric_rejected():
    r = run(f"SELECT vendor_id FROM {VW}", claimed_metrics=["made_up_metric"])
    assert E_METRIC in codes(r)


def test_variant_definition_on_row_level_table_accepted():
    r = run(f"SELECT worker_role, SAFE_DIVIDE(SUM(IF(is_complete, cost_usd, 0)), "
            f"SUM(IF(is_complete, hours_productive, 0))) AS c FROM {TS} GROUP BY worker_role",
            role="exec", claimed_metrics=["cost_per_productive_hour"])
    assert r.ok, r.violations


# ---- row scope ------------------------------------------------------------------------------
def test_row_scope_wraps_every_table_and_binds_parameter():
    r = run(f"SELECT vendor_id, SUM(hours_billed) AS h FROM {VW} GROUP BY vendor_id",
            role="vendor_manager", vendor_scope="V001")
    assert r.ok, r.violations
    assert r.params == {CFG.scope_param: "V001"}
    assert f"vendor_id = @{CFG.scope_param}" in r.sql
    assert r.sql.count(f"@{CFG.scope_param}") == 1
    # a subquery on the same table is wrapped as well
    r = run(f"SELECT vendor_id FROM {VW} WHERE hours_billed > (SELECT AVG(hours_billed) FROM {VW})",
            role="vendor_manager", vendor_scope="V001")
    assert r.ok and r.sql.count(f"@{CFG.scope_param}") == 2


def test_row_scope_missing_is_fatal():
    r = run(f"SELECT vendor_id FROM {VW}", role="vendor_manager")
    assert not r.ok and r.fatal and E_SCOPE in codes(r)


def test_row_scope_not_applied_to_unscoped_roles():
    r = run(f"SELECT vendor_id FROM {VW}", role="analyst")
    assert r.ok and not r.params


def test_empty_and_garbage_sql():
    assert not run("").ok
    assert not run("this is not sql at all )(").ok


def test_hidden_columns_in_less_obvious_positions():
    for sql in (
        f"SELECT a.vendor_id FROM {TS} a WHERE EXISTS (SELECT 1 FROM {VW} v WHERE v.vendor_id = a.vendor_id "
        f"AND a.cost_usd > 1)",                                                    # correlated subquery
        f"SELECT vendor_id, SUM(hours_billed) OVER (ORDER BY billed_rate) FROM {TS}",   # window ORDER BY
        f"SELECT vendor_id FROM {TS} QUALIFY ROW_NUMBER() OVER (ORDER BY cost_usd) = 1",
        f"SELECT vendor_id FROM {TS} WHERE vendor_id IN (SELECT vendor_id FROM {TS} WHERE cost_usd > 1)",
        f"WITH x AS (SELECT cost_usd FROM {TS}) SELECT * FROM x",
    ):
        r = run(sql, **VM)
        assert not r.ok and E_COLUMN in codes(r), sql


def test_output_alias_may_reuse_a_hidden_column_name():
    r = run(f"SELECT vendor_id, SUM(hours_billed) AS cost_usd FROM {TS} GROUP BY vendor_id "
            f"HAVING cost_usd > 1", **VM)
    assert r.ok, r.violations


CC = "`test-proj.t_curated.mart_cost_center_monthly`"


@pytest.mark.parametrize("col", ["cost_usd", f"{CC}.cost_usd", "m.cost_usd"])
def test_metric_check_ignores_how_the_column_is_qualified(col):
    """A fully qualified `project.dataset.table`.col used to leave a quoted column that never matched the
    metric formula (false E_METRIC on A07 in the full4 eval run)."""
    r = run(f"SELECT SUM({col}) AS cost_center_spend_usd FROM {CC} AS m", role="exec",
            claimed_metrics=["cost_center_spend_usd"])
    assert E_METRIC not in codes(r), r.violations


def test_metric_check_still_rejects_the_wrong_column():
    r = run(f"SELECT SUM({CC}.hours_billed) AS x FROM {CC}", role="exec", claimed_metrics=["cost_center_spend_usd"])
    assert E_METRIC in codes(r)
