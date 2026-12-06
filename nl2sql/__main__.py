"""python -m nl2sql "question" --role analyst [--scope V001] [--mode retrieval|full_context|bypass]"""
from __future__ import annotations

import argparse
import json
import os
import sys

from nl2sql import AgentConfig, NL2SQLAgent, from_env
from nl2sql.executor import BigQueryExecutor
from nl2sql.hooks import JsonlAudit, NullAudit
from nl2sql.llm import OllamaLLM
from pipeline.config import load_config
from semantic import load


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nl2sql", description=__doc__)
    ap.add_argument("question")
    ap.add_argument("--role", default="analyst", choices=["exec", "analyst", "vendor_manager"])
    ap.add_argument("--scope", help="vendor id for row-scoped roles (vendor_manager)")
    ap.add_argument("--mode", default="retrieval", choices=["retrieval", "full_context", "bypass"],
                    help="bypass = no semantic layer (A/B arm); full_context = retrieval off")
    ap.add_argument("--no-embeddings", action="store_true", help="lexical-only retrieval (skip Ollama embeddings)")
    ap.add_argument("--narrate", action="store_true", help="add an LLM-written summary")
    ap.add_argument("--audit-log", help="append JSONL audit events to this file")
    ap.add_argument("--audit-bq", action="store_true",
                    help="write audit rows to {ops}.nl2sql_audit as the audit-writer identity (fail-closed)")
    ap.add_argument("--json", action="store_true", help="print the full Answer as JSON")
    a = ap.parse_args(argv)

    cfg = from_env(load_config())
    llm = OllamaLLM(cfg)
    model = load()
    if a.audit_bq:
        from nl2sql.executor import principal_client
        from nl2sql.hooks import BigQueryAudit
        sa = os.environ.get("NL2SQL_AUDIT_PRINCIPAL", "nl2sql-audit-writer")
        audit = BigQueryAudit(principal_client(cfg, sa), f"{cfg.cfg.ops}.nl2sql_audit")
    else:
        audit = JsonlAudit(a.audit_log) if a.audit_log else NullAudit()
    if os.environ.get("NL2SQL_REQUIRE_AUDIT", "0") in ("1", "true", "yes") and not audit.durable:
        print("NL2SQL_REQUIRE_AUDIT is set but no durable audit sink is configured "
              "(use --audit-bq or --audit-log)", file=sys.stderr)
        return 2
    if not cfg.per_role_identities:
        print("warning: NL2SQL_PER_ROLE_IDENTITIES is off; every role runs as one identity, so BigQuery "
              "cannot enforce role separation", file=sys.stderr)
    agent = NL2SQLAgent(model, cfg, llm, BigQueryExecutor(cfg, model=model),
                        embedder=None if a.no_embeddings else llm.embedder(),
                        audit=audit, agent_cfg=AgentConfig(mode=a.mode, narrate=a.narrate))
    ans = agent.answer(a.question, a.role, vendor_scope=a.scope)
    if a.json:
        from dataclasses import asdict
        print(json.dumps(asdict(ans), indent=2, default=str))
        return 0 if ans.status == "ok" else 1
    print(f"[{ans.status}] {ans.answer_text}\n")
    if ans.sql:
        print("SQL:\n" + ans.sql + "\n")
    for m in ans.metrics_used:
        print(f"Metric {m['name']} [{m['unit']}]: {m['description']}\n  formula: {m['formula']}\n"
              f"  window: {m['default_window']}")
    print(f"\nattempts={len(ans.attempts)} bytes={ans.bytes_processed} latency={ans.latency_s:.1f}s "
          f"tokens={ans.in_tokens}+{ans.out_tokens} rewrites={ans.rewrites}")
    for i, at in enumerate(ans.attempts, 1):
        if at.codes:
            print(f"  attempt {i}: {', '.join(at.codes)} - {'; '.join(at.messages)}")
    return 0 if ans.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
