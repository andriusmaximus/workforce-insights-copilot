"""One place that wires a live agent (Ollama + BigQuery), shared by the CLI and the evaluation harness."""
from __future__ import annotations

import os

from nl2sql.agent import AgentConfig, NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.executor import BigQueryExecutor
from nl2sql.hooks import AuditSink, NullAudit
from nl2sql.llm import OllamaLLM
from semantic.model import SemanticModel


def build_agent(cfg: NL2SQLConfig, model: SemanticModel, *, agent_cfg: AgentConfig | None = None,
                audit: AuditSink | None = None, embeddings: bool = True,
                llm: OllamaLLM | None = None) -> NL2SQLAgent:
    """Live agent: local Ollama for generation (and embeddings unless `embeddings=False`, i.e. lexical-only
    retrieval), BigQuery executor with per-role identities as configured in `cfg`."""
    llm = llm or OllamaLLM(cfg)
    return NL2SQLAgent(model, cfg, llm, BigQueryExecutor(cfg, model=model),
                       embedder=llm.embedder() if embeddings else None,
                       audit=audit or NullAudit(), agent_cfg=agent_cfg)


def build_audit(cfg: NL2SQLConfig, *, audit_bq: bool = False, audit_log: str | None = None) -> AuditSink:
    """Audit sink from the CLI/server flags: BigQuery (fail-closed, audit-writer identity), JSONL, or none."""
    from nl2sql.hooks import JsonlAudit
    if audit_bq:
        from nl2sql.executor import principal_client
        from nl2sql.hooks import BigQueryAudit
        sa = os.environ.get("NL2SQL_AUDIT_PRINCIPAL", "nl2sql-audit-writer")
        return BigQueryAudit(principal_client(cfg, sa), f"{cfg.cfg.ops}.nl2sql_audit")
    return JsonlAudit(audit_log) if audit_log else NullAudit()


def audit_missing(audit: AuditSink) -> bool:
    """True when NL2SQL_REQUIRE_AUDIT is set but the sink does not survive the process."""
    return os.environ.get("NL2SQL_REQUIRE_AUDIT", "0") in ("1", "true", "yes") and not audit.durable
