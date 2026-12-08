"""Offline backends for the harness: a question-keyed LLM and a SQL-keyed executor fed from the gold snapshot.
Unlike nl2sql's FIFO fakes these are order-independent, so a whole gold run can be replayed in tests."""
from __future__ import annotations

import json
import re
from typing import Callable

from eval.gold import Case
from nl2sql.executor import ExecError, ExecResult
from nl2sql.guardrails import check
from nl2sql.models import E_BQ, LLMResult

_QUESTION = re.compile(r"QUESTION \(untrusted user text\)\n<<<\n(.*?)\n>>>", re.S)


def question_of(user_prompt: str) -> str:
    m = _QUESTION.search(user_prompt)
    if not m:
        raise ValueError("no question fence in the prompt")
    return m.group(1).strip()


def reply(sql: str | None = None, refusal: str | None = None, assumptions: list[str] | None = None,
          metrics: list[str] | None = None) -> str:
    return json.dumps({"sql": sql, "metrics_used": metrics or [], "assumptions": assumptions or [],
                       "refusal": refusal})


class QuestionLLM:
    """`script`: question text -> reply string, or a list of replies consumed one per call (repair attempts),
    or a callable(question, attempt_no) -> reply. Unknown questions raise, so a harness bug is loud."""

    def __init__(self, script: dict[str, str | list[str] | Callable[[str, int], str]]):
        self.script = script
        self.calls: dict[str, int] = {}

    def generate(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        q = question_of(user)
        n = self.calls[q] = self.calls.get(q, 0) + 1
        r = self.script[q]
        text = r(q, n) if callable(r) else (r[min(n, len(r)) - 1] if isinstance(r, list) else r)
        return LLMResult(text=text, in_tokens=100, out_tokens=20, latency_s=0.01)


class SnapshotExecutor:
    """Serves results keyed by the guardrail-rewritten SQL (what the agent actually executes)."""

    def __init__(self, results: dict[str, dict], dry_bytes: int = 1_000):
        self.results, self.dry_bytes = results, dry_bytes
        self.run_calls: list[tuple] = []

    def dry_run(self, sql, params, role, scope=None):
        return self.dry_bytes

    def run(self, sql, params, role, request_id, scope=None):
        self.run_calls.append((sql, role, scope))
        r = self.results.get(sql)
        if r is None:
            raise ExecError(E_BQ, "Unrecognized name or syntax error in query", repairable=True)
        return ExecResult(columns=list(r["columns"]), rows=[dict(x) for x in r["rows"]],
                          bytes_processed=self.dry_bytes, job_id="fake")


def rewritten_gold(case: Case, model, cfg) -> list[str]:
    """Gold queries after the same guardrail rewrites the agent applies (LIMIT, scope wrapper)."""
    out = []
    for sql in case.gold_queries(model, cfg.tokens):
        g = check(sql, case.role, model, cfg, vendor_scope=case.scope, metric_rules=False)
        if not g.ok:
            raise ValueError(f"{case.id}: gold rejected by guardrails: {[v.text() for v in g.violations]}")
        out.append(g.sql)
    return out


def synthetic_snapshot(cases: list[Case]) -> dict[str, list[dict]]:
    """Deterministic stand-in for gold_results.json: one tiny result per accepted reading."""
    snap: dict[str, list[dict]] = {}
    for j, c in enumerate(x for x in cases if x.expect == "answer"):
        cols = [*c.key_cols, *c.value_cols] or ["value"]
        n = len(c.gold_sql) + len(c.gold_metric)
        snap[c.id] = [{"columns": cols, "rows": [{k: 100 * (j + 1) + i for k in cols}]} for i in range(n)]
    return snap


def executor_from_snapshot(cases: list[Case], snapshot: dict[str, list[dict]], model, cfg) -> SnapshotExecutor:
    table: dict[str, dict] = {}
    for c in cases:
        if c.expect != "answer":
            continue
        for sql, res in zip(rewritten_gold(c, model, cfg), snapshot[c.id]):
            table[sql] = res
    return SnapshotExecutor(table)
