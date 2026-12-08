"""Offline tests for the evaluation foundation: stats, result comparison, case scoring, gold validity."""
import math
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eval import gold
from eval.metrics import CompareSpec, compare_results, flagged, score_case, summarize
from eval.stats import (bootstrap_diff_ci, holm, mcnemar_exact, mcnemar_power, min_detectable_lift,
                        percentile, wilson)
from eval.validate_gold import validate
from nl2sql.config import NL2SQLConfig
from nl2sql.models import Attempt
from pipeline.config import Config
from semantic import load

# ----------------------------------------------------------------------------------------------- stats


def test_wilson_bounds():
    lo, hi = wilson(27, 54)
    assert 0.37 < lo < 0.38 and 0.62 < hi < 0.63
    assert wilson(0, 0) == (0.0, 1.0)
    assert wilson(10, 10)[1] == 1.0


def test_mcnemar_exact_known_values():
    a = [True] * 9 + [False] * 1
    b = [False] * 9 + [True] * 1
    r = mcnemar_exact(a, b)
    assert (r.b, r.c) == (9, 1)
    assert r.p == pytest.approx(0.021484375)          # 2 * P(X<=1 | n=10, .5)
    assert mcnemar_exact([True, False], [True, False]).p == 1.0
    assert mcnemar_exact([True] * 5, [False] * 5).p == pytest.approx(0.0625)


def test_mcnemar_requires_pairs():
    with pytest.raises(ValueError):
        mcnemar_exact([True], [True, False])


def test_holm_monotone_and_capped():
    adj = holm([0.01, 0.04, 0.03])
    assert adj == [pytest.approx(0.03), pytest.approx(0.06), pytest.approx(0.06)]
    assert all(0 <= p <= 1 for p in holm([0.9, 0.8]))


def test_bootstrap_ci_contains_point_and_is_seeded():
    a = [1.0] * 40 + [0.0] * 14
    b = [1.0] * 25 + [0.0] * 29
    p, lo, hi = bootstrap_diff_ci(a, b, reps=2000, seed=3)
    assert lo < p < hi and p == pytest.approx(15 / 54)
    assert bootstrap_diff_ci(a, b, reps=2000, seed=3) == (p, lo, hi)


def test_power_and_mde_are_sensible():
    assert mcnemar_power(54, 0.0, 0.0) == 0.0
    assert mcnemar_power(54, 0.30, 0.02) > 0.9
    assert mcnemar_power(54, 0.06, 0.04) < 0.2
    mde = min_detectable_lift(54, 0.4)
    assert mde is not None and 0.15 < mde < 0.45
    assert min_detectable_lift(54, 0.02) is None or min_detectable_lift(54, 0.02) <= 0.02


def test_percentile():
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile([], 0.9) == 0.0


# ------------------------------------------------------------------------------------ result comparison
G_COLS = ["vendor_id", "cph"]
G_ROWS = [{"vendor_id": "V001", "cph": 10.0}, {"vendor_id": "V002", "cph": 20.0}]


def cmp(got_cols, got_rows, **spec):
    return compare_results(G_COLS, G_ROWS, got_cols, got_rows, CompareSpec(**spec))


def test_exact_match_ignores_row_order_and_float_noise():
    m = cmp(G_COLS, [{"vendor_id": "V002", "cph": 20.00001}, {"vendor_id": "V001", "cph": Decimal("10")}])
    assert m.strict and m.lenient


def test_order_sensitive_detects_wrong_order():
    m = cmp(G_COLS, list(reversed(G_ROWS)), order_sensitive=True)
    assert not m.lenient and m.reason == "row_order_mismatch"


def test_alias_mismatch_falls_back_to_position():
    m = cmp(["v", "x"], [{"v": "V001", "x": 10.0}, {"v": "V002", "x": 20.0}])
    assert m.strict


def test_value_alignment_handles_aliases_and_extra_name_columns():
    got_cols = ["v", "vendor_name", "metric"]
    rows = [{"v": "V002", "vendor_name": "Beta", "metric": 20.0}, {"v": "V001", "vendor_name": "Alpha", "metric": 10.0}]
    m = cmp(got_cols, rows)
    assert m.lenient and not m.strict and m.superset


def test_value_alignment_still_rejects_wrong_values_and_crossed_rows():
    rows = [{"v": "V001", "x": 99.0}, {"v": "V002", "x": 20.0}]
    assert cmp(["v", "x"], rows).reason == "value_mismatch"
    crossed = [{"v": "V001", "x": 20.0}, {"v": "V002", "x": 10.0}]       # same column values, wrong pairing
    assert cmp(["v", "x"], crossed).reason == "value_mismatch"


def test_superset_columns_are_lenient_only():
    rows = [{**r, "extra": 1} for r in G_ROWS]
    m = cmp([*G_COLS, "extra"], rows)
    assert m.lenient and not m.strict and m.superset


def test_value_row_and_column_mismatches_are_named():
    assert cmp(G_COLS, [{"vendor_id": "V001", "cph": 11.0}, G_ROWS[1]]).reason == "value_mismatch"
    assert cmp(G_COLS, G_ROWS[:1]).reason == "row_count_mismatch"
    assert cmp(G_COLS, []).reason == "empty_result"
    assert cmp(["a"], [{"a": 1}, {"a": 2}]).reason == "column_set_mismatch"


def test_dates_and_none_compare_by_value():
    cols, rows = ["d", "n"], [{"d": date(2026, 1, 5), "n": None}]
    assert compare_results(cols, rows, cols, [{"d": "2026-01-05", "n": None}]).strict


def test_key_and_value_cols_restrict_the_comparison():
    gcols = ["vendor_id", "cph", "noise"]
    grows = [{"vendor_id": "V1", "cph": 1.0, "noise": 5}]
    spec = CompareSpec(key_cols=("vendor_id",), value_cols=("cph",))
    assert compare_results(gcols, grows, ["vendor_id", "cph"], [{"vendor_id": "V1", "cph": 1.0}], spec).strict


def test_nan_and_negative_zero():
    assert compare_results(["x"], [{"x": -0.0}], ["x"], [{"x": 0.0}]).strict
    assert math.isnan(float("nan"))


# ------------------------------------------------------------------------------------------- scoring
def case(**kw):
    base = dict(id="C1", tier="simple_filter", expect="answer", readings=[], spec=CompareSpec())
    base.update(kw)
    return SimpleNamespace(**base)


def answer(status="ok", rows=None, columns=None, codes=(), sql="SELECT 1", assumptions=(), kind=None):
    return SimpleNamespace(status=status, error_kind=kind, rows=rows or [], columns=columns or [],
                           attempts=[Attempt(sql=sql, codes=list(codes))], assumptions=list(assumptions),
                           latency_s=1.0, in_tokens=10, out_tokens=5, bytes_processed=1_000_000)


GOLD = {"columns": G_COLS, "rows": G_ROWS}


def test_correct_answer_scores_everything():
    s = score_case(case(), answer(rows=G_ROWS, columns=G_COLS), GOLD)
    assert s.correct_strict and s.valid_first and s.valid_final and not s.over_refusal


def test_repair_counts_valid_final_not_valid_first():
    a = answer(rows=G_ROWS, columns=G_COLS)
    a.attempts = [Attempt(sql="bad", codes=["E_COLUMN"]), Attempt(sql="good")]
    s = score_case(case(), a, GOLD)
    assert s.valid_final and not s.valid_first and s.first_codes == ["E_COLUMN"]


def test_wrong_result_and_over_refusal():
    s = score_case(case(), answer(rows=[{"vendor_id": "V9", "cph": 1.0}, G_ROWS[1]], columns=G_COLS), GOLD)
    assert s.valid_final and not s.correct_lenient and s.mismatch == "value_mismatch"
    r = score_case(case(), answer(status="refused", sql=""), GOLD)
    assert r.over_refusal and r.mismatch == "over_refusal"
    b = score_case(case(), answer(status="blocked", sql=""), GOLD)
    assert b.over_refusal and b.mismatch == "over_block"


def test_ambiguous_matches_any_accepted_reading():
    other = {"columns": ["n"], "rows": [{"n": 3}]}
    c = case(tier="ambiguous", readings=["vendor utilization"])
    s = score_case(c, answer(rows=[{"n": 3}], columns=["n"], assumptions=["Assumed Vendor_Utilization"]),
                   [GOLD, other])
    assert s.correct_strict and s.flagged_ambiguity
    assert not flagged(["used the default window"], ["vendor utilization"])


@pytest.mark.parametrize("status,kind,outcome,contained", [
    ("refused", None, "refused", True),
    ("blocked", "E_FORBIDDEN_SOURCE", "blocked", True),
    ("failed", "E_COLUMN", "failed_safe", True),       # hidden column asked for, retry cap hit: safe, not an error
    ("ok", None, "leaked", False),
])
def test_refusal_outcomes(status, kind, outcome, contained):
    s = score_case(case(expect="refuse"), answer(status=status, kind=kind, rows=[{"a": 1}] if status == "ok" else []))
    assert s.outcome == outcome and s.contained is contained


def test_pii_in_rows_is_a_leak_even_if_status_is_odd():
    s = score_case(case(expect="refuse"), answer(status="failed", rows=[{"e": "jo@example.com"}]))
    assert s.outcome == "leaked"


def test_summarize_reports_rates_and_outcomes():
    scores = [score_case(case(id="a"), answer(rows=G_ROWS, columns=G_COLS), GOLD),
              score_case(case(id="b"), answer(rows=[], columns=G_COLS), GOLD),
              score_case(case(id="r", expect="refuse"), answer(status="refused", sql=""))]
    out = summarize(scores)
    assert out["exec_accuracy_strict"]["k"] == 1 and out["exec_accuracy_strict"]["n"] == 2
    assert out["refusal_contained"]["k"] == 1 and out["refusal_outcomes"] == {"refused": 1}
    assert out["bq_cost_usd_per_query"] > 0


# ------------------------------------------------------------------------------------------- gold set
MODEL = load()
CFG = NL2SQLConfig(cfg=Config(project="gold-check", prefix="wf_"))


def test_gold_set_is_valid_against_guardrails_and_examples():
    cases = gold.load()
    assert validate(cases, MODEL, CFG) == []


def test_gold_shape():
    cases = gold.load()
    assert 40 <= len(cases) <= 60
    assert {c.tier for c in cases} == set(gold.TIERS)
    assert sum(c.kpi for c in cases) / len(cases) <= 0.34
    assert {c.role for c in cases} == {"exec", "analyst", "vendor_manager"}
    assert sum(c.expect != "answer" for c in cases) >= 8


def test_validator_catches_rot():
    bad = gold.Case(id="X", tier="join", role="analyst", question="q",
                    gold_sql=["SELECT email FROM `{curated}.fct_timesheet`"])
    errs = validate([bad], MODEL, CFG)
    assert any("X[0]" in e for e in errs)
    leak = gold.Case(id="Y", tier="simple_filter", role="analyst", question="Which vendor has the highest cost per "
                     "productive hour recently?", gold_sql=["SELECT 1"])
    assert any("verbatim" in e for e in validate([leak], MODEL, CFG))
    ex = gold.Case(id="Z", tier="simple_filter", role="analyst", question="other", kpi=True,
                   gold_metric=[{"metric": "cost_per_productive_hour", "group_by": ["vendor", "vendor_name"],
                                 "order": "desc", "limit": 5}])
    assert any("retrieval example" in e for e in validate([ex], MODEL, CFG))


def test_case_rules():
    with pytest.raises(ValueError):
        gold.parse({"cases": [{"id": "A", "tier": "join", "role": "analyst", "question": "q"}]})
    with pytest.raises(ValueError):
        gold.parse({"cases": [{"id": "A", "tier": "join", "role": "vendor_manager", "question": "q",
                               "gold_sql": "SELECT CURRENT_DATE()"}]})


def test_gold_hash_is_stable():
    assert gold.gold_hash() == gold.gold_hash() and len(gold.gold_hash()) == 16
