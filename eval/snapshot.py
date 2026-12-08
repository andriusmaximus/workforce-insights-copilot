"""Gold-result snapshot (eval/gold_results.json): each accepted gold reading executed once through the same
guardrail-rewrite and per-role executor path the agent uses, so scoring never re-runs gold and the run is
reproducible. Stores the gold hash and a data fingerprint (row counts + latest dates per curated table);
a mismatch means the data moved under the gold set and the snapshot must be rebuilt."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Callable

from eval.gold import ROOT, Case
from nl2sql.executor import jsonable
from nl2sql.guardrails import check
from semantic.model import expand_tokens

SNAPSHOT_PATH = ROOT / "eval" / "gold_results.json"


class StaleSnapshot(RuntimeError):
    pass


def fingerprint(model, cfg, scalar: Callable[[str], Any]) -> dict[str, dict]:
    """`scalar(sql)` runs a one-cell query (admin identity) and returns the value."""
    out = {}
    for name, e in sorted(model.entities.items()):
        table = f"`{expand_tokens(e.table, cfg.tokens)}`"
        fp: dict[str, Any] = {"rows": int(scalar(f"SELECT COUNT(*) FROM {table}"))}
        if e.time_column:
            fp["max_" + e.time_column] = str(scalar(f"SELECT MAX({e.time_column}) FROM {table}"))
        out[name] = fp
    return out


def build(cases: list[Case], model, cfg, executor, gold_hash: str, fp: dict | None = None) -> tuple[dict, list[str]]:
    """Execute every accepted gold reading. Returns (snapshot, problems); problems include guardrail
    rejections, dry-run byte-cap breaches and execution errors (gold must itself pass the caps)."""
    snap: dict[str, list[dict]] = {}
    problems: list[str] = []
    for c in cases:
        if c.expect != "answer":
            continue
        snap[c.id] = []
        for i, sql in enumerate(c.gold_queries(model, cfg.tokens)):
            g = check(sql, c.role, model, cfg, vendor_scope=c.scope, metric_rules=False)
            if not g.ok:
                problems.append(f"{c.id}[{i}] guardrails: " + "; ".join(v.text() for v in g.violations))
                continue
            try:
                est = executor.dry_run(g.sql, g.params, c.role, c.scope)
                if est > cfg.dryrun_max_bytes:
                    problems.append(f"{c.id}[{i}] dry run {est / 1e6:.0f} MB exceeds the agent's cap")
                r = executor.run(g.sql, g.params, c.role, f"gold-{c.id}-{i}", c.scope)
            except Exception as ex:                              # noqa: BLE001
                problems.append(f"{c.id}[{i}] execution: {str(ex)[:160]}")
                continue
            if not r.rows:
                problems.append(f"{c.id}[{i}] gold returned no rows")
            snap[c.id].append({"columns": list(r.columns), "rows": jsonable(r.rows), "bytes": r.bytes_processed,
                               "sql": g.sql})
    doc = {"meta": {"gold_hash": gold_hash, "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "fingerprint": fp or {}}, "cases": snap}
    return doc, problems


def save(doc: dict, path: Path = SNAPSHOT_PATH) -> None:
    path.write_text(json.dumps(doc, indent=1, default=str) + "\n")


def load(gold_hash: str, path: Path = SNAPSHOT_PATH, current_fp: dict | None = None) -> dict[str, list[dict]]:
    if not path.exists():
        raise StaleSnapshot(f"{path.name} not found; build it with `python -m eval.validate_gold --bq`")
    doc = json.loads(path.read_text())
    if doc["meta"]["gold_hash"] != gold_hash:
        raise StaleSnapshot("gold.yaml changed since the snapshot was built; rebuild with --bq")
    if current_fp is not None and doc["meta"].get("fingerprint") not in ({}, None) \
            and doc["meta"]["fingerprint"] != current_fp:
        raise StaleSnapshot("curated data changed since the snapshot was built (fingerprint mismatch); rebuild with --bq")
    return doc["cases"]
