"""python -m app --role analyst [--scope V001] [--port 8000] [--narrate]   |   python -m app --replay"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="app", description=__doc__)
    ap.add_argument("--role", default="analyst", choices=["exec", "analyst", "vendor_manager"])
    ap.add_argument("--scope", help="vendor id for vendor_manager (fixed for the whole process)")
    ap.add_argument("--host", default="127.0.0.1", help="no auth layer: keep it on localhost")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--replay", action="store_true",
                    help="serve canned gold-set results: no Ollama, no BigQuery, no audit")
    ap.add_argument("--narrate", action="store_true",
                    help="add an LLM-written 2-3 sentence summary to each answer (extra Ollama call; live mode only)")
    ap.add_argument("--no-embeddings", action="store_true")
    ap.add_argument("--audit-log")
    ap.add_argument("--audit-bq", action="store_true")
    a = ap.parse_args(argv)

    from app.server import LiveAnswerer, create_app, load_replay
    if a.replay:
        if a.narrate:
            print("warning: --narrate has no effect with --replay (answers are canned)", file=sys.stderr)
        answerer = load_replay(a.role, a.scope)
        row_limit = 1000
        dash = None                    # no data behind canned answers: dashboards need live mode
    else:
        from nl2sql import AgentConfig, from_env
        from nl2sql.factory import audit_missing, build_agent, build_audit
        from pipeline.config import load_config
        from semantic import load
        cfg = from_env(load_config())
        model = load()
        try:
            model.roles[a.role].principal_for(a.scope)        # fail now on a missing/bad vendor scope
        except ValueError as ex:
            print(f"invalid --scope for role {a.role}: {ex}", file=sys.stderr)
            return 2
        audit = build_audit(cfg, audit_bq=a.audit_bq, audit_log=a.audit_log)
        if audit_missing(audit):
            print("NL2SQL_REQUIRE_AUDIT is set but no durable audit sink is configured "
                  "(use --audit-bq or --audit-log)", file=sys.stderr)
            return 2
        if not cfg.per_role_identities:
            print("warning: NL2SQL_PER_ROLE_IDENTITIES is off; BigQuery cannot enforce role separation",
                  file=sys.stderr)
        agent = build_agent(cfg, model, agent_cfg=AgentConfig(narrate=a.narrate), audit=audit,
                            embeddings=not a.no_embeddings)
        answerer = LiveAnswerer(agent, a.role, a.scope)
        row_limit = cfg.row_limit
        from app.dashboards import DashboardService, load_dashboards
        dash = DashboardService(agent, a.role, a.scope, load_dashboards(model, cfg.tokens))
    import uvicorn
    uvicorn.run(create_app(answerer, row_limit, dash), host=a.host, port=a.port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
