"""Audit sinks. Each request produces `begin` events (one per query about to run, written BEFORE the
query) and one final `record` event. The agent is fail-closed: if `begin` or `record` raises, the query
does not run / the result is withheld. `durable` says whether a sink survives the process: with
NL2SQL_REQUIRE_AUDIT=1 the CLI refuses to start on a non-durable sink, so "fail-closed" cannot silently
degrade to "audit nothing".
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol


class AuditSink(Protocol):
    durable: bool

    def begin(self, event: dict) -> None: ...
    def record(self, event: dict) -> None: ...


class NullAudit:
    durable = False

    def begin(self, event: dict) -> None:
        return None

    def record(self, event: dict) -> None:
        return None


class ListAudit:
    """Collects events in memory (tests). `events` holds the final records, `started` the pre-run ones."""
    durable = False

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.started: list[dict] = []

    def begin(self, event: dict) -> None:
        self.started.append(event)

    def record(self, event: dict) -> None:
        self.events.append(event)


class JsonlAudit:
    durable = True

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _write(self, event: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str) + "\n")

    def begin(self, event: dict) -> None:
        self._write(event)

    def record(self, event: dict) -> None:
        self._write(event)


# Columns of {ops}.nl2sql_audit (sql/ddl/ops.sql). Anything else in an event goes into `detail` as JSON.
AUDIT_COLUMNS = ("ts", "request_id", "phase", "role", "principal", "vendor_scope", "question",
                 "question_sha256", "status", "error_kind", "generated_sql", "executed_sql", "bq_job_id",
                 "bytes_processed", "rows_returned", "latency_s", "model", "mode", "raw_errors")


def audit_row(event: dict) -> dict:
    """Event dict -> BigQuery row. Lists/dicts are stored as JSON strings; unknown keys go to `detail`."""
    ev = dict(event)
    if ev.get("question") is not None and "question_sha256" not in ev:
        ev["question_sha256"] = hashlib.sha256(str(ev["question"]).encode()).hexdigest()
    row = {}
    for c in AUDIT_COLUMNS:
        v = ev.pop(c, None)
        row[c] = json.dumps(v, default=str) if isinstance(v, (list, dict)) else v
    row["detail"] = json.dumps(ev, default=str) if ev else None
    return row


class BigQueryAudit:
    """Streams audit rows into `{ops}.nl2sql_audit`. `insert_rows_json` does not raise on row errors,
    so the returned error list is checked and turned into an exception (which fails the request closed).
    Use a client for the dedicated audit-writer identity, never a reader principal."""
    durable = True

    def __init__(self, client, table: str):
        self.client, self.table = client, table

    def _insert(self, event: dict) -> None:
        errors = self.client.insert_rows_json(self.table, [audit_row(event)])
        if errors:
            raise RuntimeError(f"audit write rejected: {str(errors)[:200]}")

    def begin(self, event: dict) -> None:
        self._insert(event)

    def record(self, event: dict) -> None:
        self._insert(event)
