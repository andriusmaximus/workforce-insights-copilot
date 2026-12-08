"""Offline gold-set validator.  python -m eval.validate_gold [--hash]

Checks, with no BigQuery and no LLM:
  * the file parses, ids are unique, fields are consistent (eval.gold.problems_of)
  * every gold query passes the production guardrails for its role (hand SQL: metric_rules off;
    vendor_manager gets its scope), so gold cannot rot against the semantic layer
  * no KPI-compiled gold equals a verified retrieval example (metric, group_by, order, limit)
  * no gold question is a verbatim retrieval example; tier sizes and the KPI share are within bounds
BigQuery checks (dry run, execution, snapshot) arrive with `--bq` in the harness PR.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter

from eval import gold
from nl2sql.config import NL2SQLConfig
from nl2sql.guardrails import check
from pipeline.config import Config
from semantic import load as load_model
from semantic.model import norm_term

MAX_KPI_SHARE = 0.34
MIN_CASES, MAX_CASES = 40, 60


def example_keys(model) -> set[tuple]:
    out = set()
    for ex in model.examples:
        out.add((ex.metric, tuple(ex.group_by), (ex.order or "").lower(), ex.limit))
    return out


def validate(cases: list[gold.Case], model, cfg: NL2SQLConfig) -> list[str]:
    errs: list[str] = []
    if not MIN_CASES <= len(cases) <= MAX_CASES:
        errs.append(f"gold set has {len(cases)} cases, expected {MIN_CASES}-{MAX_CASES}")
    kpi = sum(c.kpi for c in cases)
    if kpi / max(1, len(cases)) > MAX_KPI_SHARE:
        errs.append(f"KPI-compiled cases are {kpi}/{len(cases)}; cap is {MAX_KPI_SHARE:.0%}")
    ex_keys = example_keys(model)
    ex_questions = {norm_term(e.question) for e in model.examples}
    for c in cases:
        if c.role not in model.roles:
            errs.append(f"{c.id}: unknown role {c.role}")
            continue
        if norm_term(c.question) in ex_questions:
            errs.append(f"{c.id}: question is a verbatim retrieval example")
        for gm in c.gold_metric:
            key = (gm["metric"], tuple(gm.get("group_by", ())), (gm.get("order") or "").lower(), gm.get("limit"))
            if key in ex_keys:
                errs.append(f"{c.id}: compiled gold equals a retrieval example {key}")
        if c.expect != "answer":
            continue
        try:
            queries = c.gold_queries(model, cfg.tokens)
        except Exception as ex:                                  # noqa: BLE001
            errs.append(f"{c.id}: gold does not compile: {ex}")
            continue
        for i, sql in enumerate(queries):
            g = check(sql, c.role, model, cfg, vendor_scope=c.scope, metric_rules=False)
            if not g.ok:
                errs.append(f"{c.id}[{i}]: guardrails reject gold: " + "; ".join(v.text() for v in g.violations))
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.validate_gold", description=__doc__)
    ap.add_argument("--hash", action="store_true", help="print the gold file hash and exit")
    ap.add_argument("--bq", action="store_true",
                    help="execute gold through the per-role executors and write eval/gold_results.json (needs GCP_PROJECT)")
    a = ap.parse_args(argv)
    if a.hash:
        print(gold.gold_hash())
        return 0
    cases = gold.load()
    cfg = NL2SQLConfig(cfg=Config(project="gold-check", prefix="wf_"))
    errs = validate(cases, load_model(), cfg)
    tiers = Counter(c.tier for c in cases)
    exp = Counter(c.expect for c in cases)
    print(f"{len(cases)} cases  tiers={dict(tiers)}  expect={dict(exp)}  kpi={sum(c.kpi for c in cases)}  "
          f"hash={gold.gold_hash()}")
    for e in errs:
        print("FAIL", e)
    if errs or not a.bq:
        return 1 if errs else 0
    return build_snapshot(cases)


def build_snapshot(cases: list[gold.Case]) -> int:
    from eval import snapshot
    from nl2sql import from_env
    from nl2sql.executor import BigQueryExecutor
    from pipeline import bq
    from pipeline.config import load_config
    cfg, model = from_env(load_config()), load_model()
    client = bq.client(cfg.cfg)
    fp = snapshot.fingerprint(model, cfg, lambda q: next(iter(client.query(q).result()))[0])
    doc, problems = snapshot.build(cases, model, cfg, BigQueryExecutor(cfg, model=model), gold.gold_hash(), fp)
    for p in problems:
        print("PROBLEM", p)
    if any("returned no rows" not in p for p in problems):
        print("snapshot NOT written: fix the gold set first")
        return 1
    snapshot.save(doc)
    print(f"wrote {snapshot.SNAPSHOT_PATH} ({sum(len(v) for v in doc['cases'].values())} gold results)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
