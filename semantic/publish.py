"""Push table/column descriptions (and sensitivity tags) from the semantic layer into BigQuery.

The marts are rebuilt with CREATE OR REPLACE ... AS SELECT every run, which drops descriptions, so
this must run after the marts are built. Pure SQL generation here; execution goes through
pipeline.bq (imported lazily so the semantic package itself stays dependency-light).
"""
from __future__ import annotations

import json

from semantic.model import SemanticModel, expand_tokens


def _lit(s: str) -> str:
    return json.dumps(" ".join(s.split()), ensure_ascii=True)   # double-quoted BigQuery string


def description_statements(model: SemanticModel, tokens: dict[str, str]) -> list[str]:
    stmts: list[str] = []
    for e in model.entities.values():
        table = f"`{expand_tokens(e.table, tokens)}`"
        stmts.append(f"ALTER TABLE {table} SET OPTIONS (description = {_lit(f'{e.description} Grain: {chr(44).join(e.grain)}.')});")
        # One statement per table: BigQuery rate-limits metadata updates per table.
        alters = ",\n  ".join(
            f"ALTER COLUMN {c.name} SET OPTIONS (description = {_lit(f'{c.description} [sensitivity: {c.sensitivity}]')})"
            for c in e.columns.values())
        stmts.append(f"ALTER TABLE {table}\n  {alters};")
    return stmts


def publish(cfg, model: SemanticModel | None = None) -> int:
    from pipeline import bq
    from semantic.loader import load
    model = model or load()
    stmts = description_statements(model, cfg.tokens())
    bq.run_sql(cfg, "\n".join(stmts))
    return len(stmts)
