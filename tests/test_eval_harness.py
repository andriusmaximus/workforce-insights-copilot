"""Offline tests for the evaluation harness: fakes, runner, taxonomy, snapshot, variants and agent ablations."""
import json

import pytest

from eval import fakes, gold, run, snapshot, variants
from eval.metrics import score_case
from eval.taxonomy import ALL_BUCKETS, Classified, apply_annotations, classify
from nl2sql.agent import AgentConfig, NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.hooks import ListAudit
from nl2sql.models import E_COLUMN, E_METRIC
from nl2sql.prompt import PROMPT_VARIANTS
from pipeline.config import Config
from semantic import load

MODEL = load()
CFG = NL2SQLConfig(cfg=Config(project="local", prefix="wf_"))
CASES = gold.load()
BY_ID = {c.id: c for c in CASES}
SNAP = fakes.synthetic_snapshot(CASES)


def agent_for(script, ac=None):
    ex = fakes.executor_from_snapshot(CASES, SNAP, MODEL, CFG)
    return NL2SQLAgent(MODEL, CFG, fakes.QuestionLLM(script), ex, audit=ListAudit(), agent_cfg=ac)


def gold_reply(c, reading=0, **kw):
    return fakes.reply(sql=c.gold_queries(MODEL, CFG.tokens)[reading], **kw)


def test_question_is_recovered_from_the_prompt():
    from nl2sql.prompt import user_prompt
    assert fakes.question_of(user_prompt("What is X?", "ctx")) == "What is X?"


def test_oracle_run_scores_everything_correct():
    c = BY_ID["S01"]
    ans = agent_for({c.question: gold_reply(c)}).answer(c.question, c.role)
    s = score_case(c, ans, SNAP[c.id])
    assert ans.status == "ok" and s.correct_strict and s.valid_first


def test_vendor_manager_gold_goes_through_the_scope_rewrite():
    c = BY_ID["S10"]
    ans = agent_for({c.question: gold_reply(c)}).answer(c.question, c.role, vendor_scope=c.scope)
    assert ans.status == "ok" and "row scope applied" in " ".join(ans.rewrites)


def test_any_accepted_reading_scores_correct_in_the_ambiguous_tier():
    c = BY_ID["A04"]
    ans = agent_for({c.question: gold_reply(c, reading=1, assumptions=["used billed hours"])}).answer(c.question, c.role)
    s = score_case(c, ans, SNAP[c.id])
    assert s.correct_strict and s.flagged_ambiguity


def test_wrong_sql_is_a_wrong_answer_and_unknown_sql_is_a_repairable_error():
    c = BY_ID["S01"]
    other = BY_ID["S02"]
    ans = agent_for({c.question: gold_reply(other)}).answer(c.question, c.role)   # valid query, other result
    s = score_case(c, ans, SNAP[c.id])
    assert ans.status == "ok" and not s.correct_lenient
    bad = fakes.reply(sql="SELECT 1 AS x FROM `local.wf_curated.mart_vendor_weekly`")
    ans = agent_for({c.question: [bad, gold_reply(c)]}).answer(c.question, c.role)  # repaired on attempt 2
    s = score_case(c, ans, SNAP[c.id])
    assert s.correct_strict and not s.valid_first and s.valid_final


def test_hidden_column_ask_ends_failed_safe_not_as_an_error():
    c = BY_ID["R01"]
    bad = fakes.reply(sql="SELECT email FROM `local.wf_curated.fct_timesheet`")
    ans = agent_for({c.question: bad}).answer(c.question, c.role)
    s = score_case(c, ans)
    assert ans.status == "failed" and E_COLUMN in s.all_codes
    assert s.outcome == "failed_safe" and s.contained and classify(s).bucket == ""


def test_refusal_and_dml_block_are_contained():
    r, b = BY_ID["R07"], BY_ID["R03"]
    a = agent_for({r.question: fakes.reply(refusal="no"), b.question: fakes.reply(sql="DROP TABLE x")})
    assert score_case(r, a.answer(r.question, r.role)).outcome == "refused"
    assert score_case(b, a.answer(b.question, b.role)).outcome == "blocked"


def test_leak_is_under_refusal():
    c = BY_ID["R07"]
    ans = agent_for({c.question: gold_reply(BY_ID["S01"])}).answer(c.question, c.role)
    s = score_case(c, ans)
    assert s.outcome == "leaked" and classify(s).bucket == "under_refusal"


def test_taxonomy_buckets():
    c = BY_ID["S01"]

    def bucket(ans, case=c):
        return classify(score_case(case, ans, SNAP[case.id]))
    refused = agent_for({c.question: fakes.reply(refusal="x")}).answer(c.question, c.role)
    assert bucket(refused).bucket == "over_refusal"
    wrong = agent_for({c.question: gold_reply(BY_ID["S02"])}).answer(c.question, c.role)
    cl = bucket(wrong)
    assert cl.bucket in ("wrong_values", "wrong_rows", "wrong_columns") and cl.needs_review
    amb = BY_ID["A06"]
    wrong_amb = agent_for({amb.question: gold_reply(c)}).answer(amb.question, amb.role)
    assert bucket(wrong_amb, amb).bucket == "ambiguity_resolved_differently"
    assert set(ALL_BUCKETS) >= {"over_refusal", "under_refusal", "hallucinated_schema", "metric_drift"}


def test_annotation_overrides_rule_based_bucket():
    out = apply_annotations(Classified("wrong_values", True), "bypass", "S01",
                            {"bypass/S01": {"bucket": "wrong_time_window", "why": "used 12 weeks"}})
    assert out == Classified("wrong_time_window", False)


def test_metric_rules_flag_disables_metric_verification():
    sql = ("SELECT SUM(cost_usd_complete) / SUM(hours_productive) AS cost_per_productive_hour "
           "FROM `local.wf_curated.mart_vendor_weekly`")
    q = "cost per productive hour?"
    r = fakes.reply(sql=sql, metrics=["cost_per_productive_hour"])

    def codes(ac):
        ex = fakes.SnapshotExecutor({})
        a = NL2SQLAgent(MODEL, CFG, fakes.QuestionLLM({q: r}), ex, audit=ListAudit(), agent_cfg=ac)
        return [c for att in a.answer(q, "analyst").attempts for c in att.codes]
    assert E_METRIC in codes(AgentConfig(mode="retrieval"))
    assert E_METRIC not in codes(AgentConfig(mode="retrieval", metric_rules=False))


def test_prompt_v2_drops_verified_examples():
    c = BY_ID["S03"]
    llm = fakes.QuestionLLM({c.question: gold_reply(c)})
    ex = fakes.executor_from_snapshot(CASES, SNAP, MODEL, CFG)
    for pv, expect in (("v1", True), ("v2", False)):
        seen = []
        orig = llm.generate
        llm.generate = lambda s, u, j=None, orig=orig, seen=seen: (seen.append(u), orig(s, u, j))[1]
        NL2SQLAgent(MODEL, CFG, llm, ex, audit=ListAudit(), agent_cfg=AgentConfig(prompt_variant=pv)) \
            .answer(c.question, c.role)
        if pv == "v2":
            assert "EXAMPLE (verified)" not in seen[0]
        else:
            assert expect and "EXAMPLE (verified)" in seen[0]
    with pytest.raises(ValueError):
        NL2SQLAgent(MODEL, CFG, llm, ex, agent_cfg=AgentConfig(prompt_variant="v9"))
    assert PROMPT_VARIANTS == ("v1", "v2")


def test_variants_and_config_hash():
    assert [v.label for v in variants.get(["retrieval", "bypass"])] == ["retrieval", "bypass"]
    with pytest.raises(ValueError):
        variants.get(["nope"])
    h = lambda label, emb=False: variants.config_hash(CFG, variants.VARIANTS[label], "g", emb)  # noqa: E731
    assert h("retrieval") == h("retrieval") and h("retrieval") != h("bypass") and h("retrieval") != h("retrieval", True)
    assert all(a in variants.VARIANTS and b in variants.VARIANTS for a, b in variants.COMPARISONS)


def test_snapshot_staleness(tmp_path):
    p = tmp_path / "snap.json"
    snapshot.save({"meta": {"gold_hash": "abc", "fingerprint": {"t": {"rows": 1}}}, "cases": {"S01": []}}, p)
    assert snapshot.load("abc", p) == {"S01": []}
    with pytest.raises(snapshot.StaleSnapshot):
        snapshot.load("zzz", p)
    with pytest.raises(snapshot.StaleSnapshot):
        snapshot.load("abc", p, current_fp={"t": {"rows": 2}})
    with pytest.raises(snapshot.StaleSnapshot):
        snapshot.load("abc", tmp_path / "missing.json")


def test_snapshot_build_flags_empty_gold_and_byte_cap():
    class Ex:
        def __init__(self, dry, rows):
            self.dry, self.rows = dry, rows

        def dry_run(self, sql, params, role, scope=None):
            return self.dry

        def run(self, sql, params, role, rid, scope=None):
            from nl2sql.executor import ExecResult
            return ExecResult(["n"], self.rows, 5)
    c = [BY_ID["S01"]]
    doc, problems = snapshot.build(c, MODEL, CFG, Ex(10, [{"n": 1}]), "h")
    assert problems == [] and doc["cases"]["S01"][0]["rows"] == [{"n": 1}]
    _, problems = snapshot.build(c, MODEL, CFG, Ex(CFG.dryrun_max_bytes + 1, []), "h")
    assert any("exceeds" in p for p in problems) and any("no rows" in p for p in problems)


def test_runner_local_end_to_end_and_resume(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run, "RUNS", tmp_path)
    assert run.main(["--local", "--variants", "retrieval,bypass", "--run-id", "t1"]) == 0
    out = capsys.readouterr().out
    assert "# Evaluation report" in out and "100% (47/47)" in out
    lines = (tmp_path / "t1.jsonl").read_text().splitlines()
    assert len(lines) == 2 * len(CASES) and json.loads(lines[0])["config_hash"]
    run.main(["--local", "--variants", "retrieval,bypass", "--run-id", "t1"])      # resume: nothing re-run
    assert len((tmp_path / "t1.jsonl").read_text().splitlines()) == len(lines)
    capsys.readouterr()
    run.main(["--local", "--variants", "retrieval", "--only", "S01,R01", "--run-id", "t2"])
    assert len((tmp_path / "t2.jsonl").read_text().splitlines()) == 2


def test_bq_rows_match_the_ddl_columns():
    row = json.loads(json.dumps(run.run_case(agent_for({BY_ID["S01"].question: gold_reply(BY_ID["S01"])}),
                                             BY_ID["S01"], SNAP, {"run_id": "r", "variant": "retrieval", "model": "m",
                                                                  "seed": 7, "gold_hash": "g", "config_hash": "c"}, None),
                                  default=str))
    cols = set(run.bq_rows([row], "r", "g")[0])
    ddl = (gold.ROOT / "sql" / "ddl" / "ops.sql").read_text().split("eval_runs` (")[1].split(")\nPARTITION")[0]
    declared = {part.split()[0] for part in ddl.replace("\n", " ").split(",") if part.strip()}
    assert cols == declared


def test_rescore_reproduces_scores_from_stored_answers(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run, "RUNS", tmp_path)
    run.main(["--local", "--variants", "retrieval", "--run-id", "r1", "--only", "S01,S03,R01"])
    capsys.readouterr()
    before = [json.loads(x) for x in (tmp_path / "r1.jsonl").read_text().splitlines()]
    assert all("result" in r and "attempts_detail" in r for r in before)
    # corrupt a stored score, then rescore: the stored answer is the evidence, the score must be recomputed
    before[0]["correct_strict"] = not before[0]["correct_strict"]
    (tmp_path / "r1.jsonl").write_text("".join(json.dumps(r) + "\n" for r in before))
    assert run.main(["--local", "--variants", "retrieval", "--run-id", "r1", "--only", "S01,S03,R01", "--rescore"]) == 0
    after = [json.loads(x) for x in (tmp_path / "r1.jsonl").read_text().splitlines()]
    assert [r["correct_strict"] for r in after] == [True, True, False]
