"""Evaluation runner.

  python -m eval.run --variants retrieval,bypass [--only S01,J02] [--limit 5] [--embeddings]
                     [--run-id ID]    # resume: skips (variant, case) rows already in eval/runs/ID.jsonl
                     [--local]        # offline plumbing check: oracle LLM + synthetic snapshot, no Ollama/BigQuery
                     [--no-bq] [--md docs/eval/report.md]

Live runs need Ollama, BigQuery, the per-role service accounts (nl2sql/setup_principals.sh) and a gold snapshot
(python -m eval.validate_gold --bq). Retrieval is lexical-only except for arms that declare embeddings (retrieval_hybrid) or --embeddings;
the setting is part of each arm's config hash.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

import yaml

from eval import fakes, gold, report, snapshot, variants
from eval.metrics import bq_cost_usd, score_case
from eval.taxonomy import apply_annotations, classify
from nl2sql.agent import NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.hooks import ListAudit

RUNS = gold.ROOT / "eval" / "runs"
ANNOTATIONS = gold.ROOT / "eval" / "annotations.yaml"
DEFAULT_MD = gold.ROOT / "docs" / "eval" / "report.md"
RESULT_ROWS_KEPT = 200          # stored per answer so a run can be re-scored offline


def read_done(path: Path) -> tuple[list[dict], set[tuple[str, str]]]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    return rows, {(r["variant"], r["case_id"]) for r in rows}


def run_case(agent: NL2SQLAgent, case: gold.Case, snap: dict, meta: dict, annotations: dict | None) -> dict:
    ans = agent.answer(case.question, case.role, vendor_scope=case.scope)
    s = score_case(case, ans, snap.get(case.id))
    cl = apply_annotations(classify(s), meta["variant"], case.id, annotations)
    return {**meta, **asdict(s), "role": case.role, "taxonomy": cl.bucket, "needs_review": cl.needs_review,
            "mode": ans.mode, "prompt_variant": ans.prompt_variant, "sql": ans.sql,
            "assumptions": ans.assumptions, "bq_cost_usd": bq_cost_usd(ans.bytes_processed),
            "attempts_detail": [{"sql": a.sql, "codes": a.codes} for a in ans.attempts],
            "result": {"columns": ans.columns, "rows": ans.rows[:RESULT_ROWS_KEPT]}}


def rescore(rows: list[dict], cases: list[gold.Case], snap: dict, annotations: dict | None) -> list[dict]:
    """Re-run scoring and classification on stored answers (no LLM, no BigQuery). Used when the comparison
    rule changes; the model's answers are the evidence and stay untouched."""
    from types import SimpleNamespace

    from nl2sql.models import Attempt
    by_id = {c.id: c for c in cases}
    out = []
    for r in rows:
        c = by_id[r["case_id"]]
        ans = SimpleNamespace(
            status=r["status"], error_kind=r["error_kind"], rows=r["result"]["rows"], columns=r["result"]["columns"],
            attempts=[Attempt(sql=a["sql"], codes=a["codes"]) for a in r["attempts_detail"]],
            assumptions=r["assumptions"], latency_s=r["latency_s"], in_tokens=r["in_tokens"],
            out_tokens=r["out_tokens"], bytes_processed=r["bytes_processed"])
        s = score_case(c, ans, snap.get(c.id))
        cl = apply_annotations(classify(s), r["variant"], c.id, annotations)
        out.append({**r, **asdict(s), "taxonomy": cl.bucket, "needs_review": cl.needs_review})
    return out


def oracle_llm(cases: list[gold.Case], model, cfg) -> fakes.QuestionLLM:
    """--local: answers every answerable question with its first gold SQL and refuses the rest."""
    script = {}
    for c in cases:
        if c.expect == "answer":
            script[c.question] = fakes.reply(sql=c.gold_queries(model, cfg.tokens)[0], assumptions=["oracle"])
        else:
            script[c.question] = fakes.reply(refusal="not permitted")
    return fakes.QuestionLLM(script)


def bq_rows(rows: list[dict], run_id: str, gold_hash: str) -> list[dict]:
    ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out = []
    for r in rows:
        out.append({"run_id": run_id, "ts": ts, "arm": r["variant"], "variant": r["variant"], "model": r["model"],
                    "mode": r["mode"], "prompt_variant": r["prompt_variant"], "seed": r["seed"],
                    "config_hash": r["config_hash"], "gold_hash": gold_hash, "case_id": r["case_id"],
                    "tier": r["tier"], "role": r["role"], "expect": r["expect"], "status": r["status"],
                    "outcome": r["outcome"], "error_kind": r["error_kind"], "taxonomy": r["taxonomy"],
                    "first_codes": ",".join(r["first_codes"]), "valid_first": r["valid_first"],
                    "valid_final": r["valid_final"], "correct_strict": r["correct_strict"],
                    "correct_lenient": r["correct_lenient"], "contained": r["contained"],
                    "over_refusal": r["over_refusal"], "flagged_ambiguity": r["flagged_ambiguity"],
                    "mismatch": r["mismatch"], "attempts": r["attempts"], "latency_s": r["latency_s"],
                    "in_tokens": r["in_tokens"], "out_tokens": r["out_tokens"],
                    "bytes_processed": r["bytes_processed"], "bq_cost_usd": r["bq_cost_usd"]})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.run", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--variants", default="retrieval,bypass")
    ap.add_argument("--only", help="comma list of case ids")
    ap.add_argument("--limit", type=int, help="first N gold cases only (smoke run)")
    ap.add_argument("--embeddings", action="store_true", help="force Ollama embeddings on for every arm (default: only arms that declare it, e.g. retrieval_hybrid)")
    ap.add_argument("--run-id", help="resume or name a run")
    ap.add_argument("--rescore", action="store_true", help="re-score the stored answers of --run-id; no model calls")
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--no-bq", action="store_true", help="do not write wf_ops.eval_runs")
    ap.add_argument("--md", default=str(DEFAULT_MD))
    a = ap.parse_args(argv)

    cases = gold.load()
    ghash = gold.gold_hash()
    if a.only:
        keep = set(a.only.split(","))
        cases = [c for c in cases if c.id in keep]
    if a.limit:
        cases = cases[: a.limit]
    chosen = variants.get(a.variants.split(","))
    run_id = a.run_id or f"eval-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:4]}"
    RUNS.mkdir(parents=True, exist_ok=True)
    out_path = RUNS / f"{run_id}.jsonl"
    done_rows, done = read_done(out_path)
    annotations = yaml.safe_load(ANNOTATIONS.read_text()) if ANNOTATIONS.exists() else None

    from semantic import load as load_model
    model = load_model()
    if a.local:
        from pipeline.config import Config
        cfg = NL2SQLConfig(cfg=Config(project="local", prefix="wf_"))
        snap = fakes.synthetic_snapshot(cases)
        executor = fakes.executor_from_snapshot(cases, snap, model, cfg)
        llm = oracle_llm(cases, model, cfg)
        make_agent = lambda v: NL2SQLAgent(model, cfg, llm, executor, audit=ListAudit(), agent_cfg=v.agent_cfg)  # noqa: E731
    else:
        from nl2sql import from_env
        from nl2sql.factory import build_agent
        from nl2sql.llm import OllamaLLM
        from pipeline.config import load_config
        cfg = from_env(load_config())
        if not cfg.per_role_identities:
            print("warning: per-role identities are off; role separation is not enforced for this run", file=sys.stderr)
        try:
            snap = snapshot.load(ghash)
        except snapshot.StaleSnapshot as ex:
            print(ex, file=sys.stderr)
            return 2
        llm = OllamaLLM(cfg)
        make_agent = lambda v: build_agent(cfg, model, agent_cfg=v.agent_cfg, audit=ListAudit(),   # noqa: E731
                                           embeddings=a.embeddings or v.embeddings, llm=llm)

    rows = list(done_rows)
    new_rows: list[dict] = []
    if a.rescore:
        if not a.run_id or not done_rows:
            print("--rescore needs an existing --run-id", file=sys.stderr)
            return 2
        rows = rescore(done_rows, gold.load(), snap, annotations)
        out_path.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
        chosen = [v for v in chosen if v.label in {r["variant"] for r in rows}]
    for v in ([] if a.rescore else chosen):
        agent = make_agent(v)
        meta = {"run_id": run_id, "variant": v.label, "model": cfg.model, "seed": cfg.seed, "gold_hash": ghash,
                "config_hash": variants.config_hash(cfg, v, ghash, a.embeddings or v.embeddings)}
        for c in cases:
            if (v.label, c.id) in done:
                continue
            row = run_case(agent, c, snap, meta, annotations)
            rows.append(row)
            new_rows.append(row)
            with out_path.open("a") as f:
                f.write(json.dumps(row, default=str) + "\n")
            print(f"{v.label:16} {c.id:4} {row['status']:8} strict={row['correct_strict']!s:5} "
                  f"{row['taxonomy'] or '-':26} {row['latency_s']:.1f}s", flush=True)

    scoped = [r for r in rows if r["variant"] in {v.label for v in chosen} and r["case_id"] in {c.id for c in cases}]
    md = report.render(scoped, run_id=run_id, gold_hash=ghash, comparisons=variants.COMPARISONS,
                       kpi_ids={c.id for c in gold.load() if c.kpi}, model=cfg.model, annotations=annotations,
                       embeddings={k: (v.embeddings or a.embeddings) for k, v in variants.VARIANTS.items()})
    if not a.local:
        Path(a.md).parent.mkdir(parents=True, exist_ok=True)
        Path(a.md).write_text(md)
        print(f"report -> {a.md}")
    else:
        print(md)
    new_scoped = [r for r in new_rows if r in scoped]       # only rows produced now: re-runs never duplicate in BigQuery
    if not a.no_bq and not a.local and new_scoped:
        from pipeline import bq
        errs = bq.client(cfg.cfg).insert_rows_json(f"{cfg.cfg.ops}.eval_runs", bq_rows(new_scoped, run_id, ghash))
        if errs:
            raise RuntimeError(f"eval_runs write rejected: {str(errs)[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
