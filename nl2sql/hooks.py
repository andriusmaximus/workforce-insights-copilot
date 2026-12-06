"""Extension points for components 4 (audit table) and 7 (charts). The default sinks do nothing
or append JSONL, so the agent works without either."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol


class AuditSink(Protocol):
    def record(self, event: dict) -> None: ...


class NullAudit:
    def record(self, event: dict) -> None:
        return None


class ListAudit:
    """Collects events in memory (tests)."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def record(self, event: dict) -> None:
        self.events.append(event)


class JsonlAudit:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def record(self, event: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, default=str) + "\n")
