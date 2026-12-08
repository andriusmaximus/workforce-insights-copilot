"""One place that wires a live agent (Ollama + BigQuery), shared by the CLI and the evaluation harness."""
from __future__ import annotations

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
