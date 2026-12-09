"""Result types shared by the agent, guardrails and (later) the evaluation harness."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Stable error codes: the taxonomy for component 6 maps these directly.
E_PARSE, E_JSON, E_MULTI, E_DML = "E_PARSE", "E_JSON", "E_MULTI", "E_DML"
E_PARAM, E_FUNC, E_TABLE, E_FORBIDDEN_SOURCE = "E_PARAM", "E_FUNC", "E_TABLE", "E_FORBIDDEN_SOURCE"
E_ROLE_ENTITY, E_COLUMN, E_JOIN = "E_ROLE_ENTITY", "E_COLUMN", "E_JOIN"
E_METRIC, E_SCOPE = "E_METRIC", "E_SCOPE"
E_BYTES, E_BQ, E_INFRA, E_EMPTY_SQL = "E_BYTES", "E_BQ", "E_INFRA", "E_EMPTY_SQL"
# Data-layer denial (BigQuery refused what the guardrails allowed) and audit failure (fail-closed).
E_ACCESS, E_AUDIT = "E_ACCESS", "E_AUDIT"


@dataclass(frozen=True)
class Violation:
    code: str
    message: str
    fatal: bool = False        # fatal -> blocked, never sent back for repair

    def text(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass
class GuardResult:
    ok: bool
    sql: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    violations: list[Violation] = field(default_factory=list)
    rewrites: list[str] = field(default_factory=list)
    metrics_verified: list[str] = field(default_factory=list)

    @property
    def fatal(self) -> bool:
        return any(v.fatal for v in self.violations)


@dataclass
class LLMResult:
    text: str
    in_tokens: int = 0
    out_tokens: int = 0
    latency_s: float = 0.0


@dataclass
class Attempt:
    sql: str
    codes: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    in_tokens: int = 0
    out_tokens: int = 0
    latency_s: float = 0.0


@dataclass
class Answer:
    status: str                         # ok | refused | blocked | failed
    question: str = ""
    role: str = ""
    answer_text: str = ""
    sql: str = ""                       # the SQL that actually ran (after guardrail rewrites)
    metrics_used: list[dict] = field(default_factory=list)   # definitions, verified against the SQL
    metrics_claimed: list[str] = field(default_factory=list)
    metric_mismatch: bool = False
    assumptions: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    column_types: list[str] = field(default_factory=list)   # BigQuery types parallel to columns (may be empty)
    rows: list[dict] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    rewrites: list[str] = field(default_factory=list)
    bytes_processed: int = 0
    latency_s: float = 0.0
    in_tokens: int = 0
    out_tokens: int = 0
    error_kind: str | None = None
    refusal_reason: str | None = None
    model: str = ""
    mode: str = "retrieval"
    prompt_variant: str = "v1"
    seed: int = 0
    request_id: str = ""
    principal: str = ""                 # service account the query ran as (data-layer identity)
    job_id: str = ""                    # BigQuery job of the executed query, for joining to audit logs
    chart_hint: dict | None = None      # filled by component 7
