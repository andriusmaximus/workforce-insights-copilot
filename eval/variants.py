"""Experiment arms. All arms share model, seed, temperature 0, retrieval settings and gold set; only the field
under test differs. Known confound, stated in the report: retrieval vs bypass bundles three things (the metric
context, E_METRIC enforcement and its repair feedback); the `no_metric_rules` arm isolates the second."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from nl2sql.agent import AgentConfig
from nl2sql.config import NL2SQLConfig


@dataclass(frozen=True)
class Variant:
    label: str
    agent_cfg: AgentConfig
    what: str
    embeddings: bool = False      # hybrid retrieval (BM25 + Ollama embeddings) instead of lexical-only


VARIANTS: dict[str, Variant] = {v.label: v for v in (
    Variant("retrieval", AgentConfig(mode="retrieval"), "production: retrieved metrics, schema, joins, examples"),
    Variant("retrieval_hybrid", AgentConfig(mode="retrieval"),
            "production retrieval: BM25 fused with embedding cosine (the other arms are lexical-only)", embeddings=True),
    Variant("bypass", AgentConfig(mode="bypass"), "no semantic layer: table and column names only"),
    Variant("full_context", AgentConfig(mode="full_context"), "retrieval off: everything the role may use"),
    Variant("no_metric_rules", AgentConfig(mode="retrieval", metric_rules=False),
            "retrieval context but no metric-formula verification / E_METRIC repair"),
    Variant("prompt_v2", AgentConfig(mode="retrieval", prompt_variant="v2"), "retrieval without verified examples"),
)}

# (A, B): A is the treatment, B the baseline; lift = acc(A) - acc(B).
COMPARISONS = [("retrieval", "bypass"), ("retrieval_hybrid", "retrieval"), ("retrieval_hybrid", "bypass"), ("retrieval", "no_metric_rules"), ("retrieval", "full_context"),
               ("retrieval", "prompt_v2")]


def get(labels: list[str]) -> list[Variant]:
    unknown = [x for x in labels if x not in VARIANTS]
    if unknown:
        raise ValueError(f"unknown variants {unknown}; choose from {sorted(VARIANTS)}")
    return [VARIANTS[x] for x in labels]


def config_hash(cfg: NL2SQLConfig, v: Variant, gold_hash: str, embeddings: bool | None = None) -> str:
    """Identifies everything that can change an answer, so two runs with the same hash are comparable."""
    embeddings = v.embeddings if embeddings is None else embeddings
    blob = {"model": cfg.model, "seed": cfg.seed, "num_ctx": cfg.num_ctx, "top_k": cfg.top_k,
            "max_retries": cfg.max_retries, "row_limit": cfg.row_limit, "embeddings": embeddings,
            "embed_model": cfg.embed_model if embeddings else None, "agent": asdict(v.agent_cfg),
            "gold": gold_hash}
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()[:12]
