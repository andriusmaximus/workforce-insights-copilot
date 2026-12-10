"""Curated dashboards (component 7). A tile is a metric plus dimensions from `semantic/dashboards.yaml`.

The SQL is compiled by `semantic.compiler` (never written here) and then runs through the SAME agent path as a
chat question: guardrails, per-role identity, dry run, fail-closed audit. The only difference is that the
"model" is a stub that returns the compiled SQL, so a dashboard can never reach data a chat question could not,
and every tile load leaves an audit row (question `[dashboard] <dashboard>/<tile>`).
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

from nl2sql.agent import AgentConfig, NL2SQLAgent
from nl2sql.llm import LLMResult
from nl2sql.models import Answer
from semantic.compiler import compile_metric
from semantic.model import SemanticModel

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "semantic" / "dashboards.yaml"


@dataclass(frozen=True)
class Tile:
    id: str
    title: str
    metric: str
    group_by: tuple[str, ...]
    order: str | None
    limit: int | None
    sql: str
    params: dict


@dataclass(frozen=True)
class Dashboard:
    id: str
    title: str
    tiles: tuple[Tile, ...]


def load_dashboards(model: SemanticModel, tokens: dict[str, str] | None = None,
                    path: Path = DEFAULT_PATH) -> tuple[Dashboard, ...]:
    """Parse and compile every tile. Raises ValueError naming the tile when a metric or dimension is unknown."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["dashboards"]
    out, seen = [], set()
    for d in raw:
        tiles = []
        for t in d["tiles"]:
            key = (d["id"], t["id"])
            if key in seen:
                raise ValueError(f"duplicate tile {d['id']}/{t['id']}")
            seen.add(key)
            try:
                c = compile_metric(model, t["metric"], tuple(t.get("group_by", ())), order=t.get("order"),
                                   limit=t.get("limit"), tokens=tokens)
            except Exception as ex:                          # noqa: BLE001
                raise ValueError(f"tile {d['id']}/{t['id']}: {ex}") from ex
            tiles.append(Tile(t["id"], t["title"], t["metric"], tuple(t.get("group_by", ())), t.get("order"),
                              t.get("limit"), c.sql, dict(c.params)))
        out.append(Dashboard(d["id"], d["title"], tuple(tiles)))
    return tuple(out)


class _TileLLM:
    """Stands in for the model: returns the compiled SQL and claims the tile's metric."""

    def __init__(self):
        self.sql, self.metric = "", ""

    def generate(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        text = json.dumps({"sql": self.sql, "metrics_used": [self.metric], "assumptions": [], "refusal": None})
        return LLMResult(text=text, in_tokens=0, out_tokens=0)


class DashboardService:
    """Runs tiles as one fixed role/scope. Results are cached per tile for `ttl` seconds (the data feed is a
    daily batch, so repeated page loads must not re-query BigQuery); failures are never cached."""

    def __init__(self, agent: NL2SQLAgent, role: str, scope: str | None, dashboards: tuple[Dashboard, ...],
                 ttl: float = 600.0, clock=time.monotonic):
        self._llm = _TileLLM()
        self._agent = NL2SQLAgent(agent.model, agent.cfg, self._llm, agent.executor, embedder=None,
                                  audit=agent.audit, agent_cfg=AgentConfig(narrate=False))
        self.role, self.scope, self.dashboards = role, scope, dashboards
        self._tiles = {(d.id, t.id): t for d in dashboards for t in d.tiles}
        self._ttl, self._clock = ttl, clock
        self._cache: dict[tuple[str, str], tuple[float, Answer]] = {}
        self._lock = threading.Lock()          # the agent fills lazy caches and the stub is stateful

    def structure(self) -> list[dict]:
        return [{"id": d.id, "title": d.title, "tiles": [{"id": t.id, "title": t.title} for t in d.tiles]}
                for d in self.dashboards]

    def has(self, dashboard_id: str, tile_id: str) -> bool:
        return (dashboard_id, tile_id) in self._tiles

    def title(self, dashboard_id: str, tile_id: str) -> str:
        return self._tiles[(dashboard_id, tile_id)].title

    def run(self, dashboard_id: str, tile_id: str) -> Answer:
        key = (dashboard_id, tile_id)
        tile = self._tiles[key]
        with self._lock:
            hit = self._cache.get(key)
            if hit and self._clock() - hit[0] < self._ttl:
                return hit[1]
            self._llm.sql, self._llm.metric = tile.sql, tile.metric
            ans = self._agent.answer(f"[dashboard] {dashboard_id}/{tile_id}", self.role, vendor_scope=self.scope)
            if ans.status == "ok":
                self._cache[key] = (self._clock(), ans)
            return ans
