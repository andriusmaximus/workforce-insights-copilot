"""Component 7: chat API. One endpoint, POST /api/ask {question}.

Role and vendor scope are fixed when the process starts and are never read from the request (no
body field, no header). The browser only supplies the question. The response is a whitelist built
here from the finished `Answer`; nothing else on the Answer (attempts, raw errors, principal, job
id) ever leaves the process.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from nl2sql.agent import scrub_narration
from nl2sql.charts import build_chart
from nl2sql.models import Answer

STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; "
       "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
GENERIC = {
    "failed": "The question could not be answered. Try rephrasing it or narrowing it down.",
    "blocked": "This request was blocked by policy.",
}
# The agent reports a role that may not read a table as a repairable guardrail failure; for a dashboard tile
# (fixed SQL, no model to repair it) that is simply "not available".
_DENIED_KINDS = {"E_ROLE_ENTITY", "E_ACCESS", "E_SCOPE", "E_FORBIDDEN_SOURCE"}
_DEFINITION_KEYS = ("name", "unit", "description", "formula", "table", "default_window")


class Answerer(Protocol):
    mode: str            # "live" | "replay"
    role: str
    scope: str | None

    def ask(self, question: str) -> Answer: ...


class LiveAnswerer:
    """Wraps the agent. `answer()` is synchronous and slow (local model) and the agent fills lazy
    caches, so requests are serialised."""
    mode = "live"

    def __init__(self, agent, role: str, scope: str | None):
        self.agent, self.role, self.scope = agent, role, scope
        self._lock = threading.Lock()

    def ask(self, question: str) -> Answer:
        with self._lock:
            return self.agent.answer(question, self.role, vendor_scope=self.scope)


class ReplayAnswerer:
    """Canned results from the gold snapshot. Never touches the agent, BigQuery or the audit sink, so
    the UI shows a fixed REPLAY banner. Only answers questions whose gold case matches the role/scope."""
    mode = "replay"

    def __init__(self, role: str, scope: str | None, cases: list, results: dict):
        self.role, self.scope = role, scope
        self._cases = {c.question.strip().lower(): c for c in cases}
        self._results = results

    def examples(self) -> list[str]:
        return [c.question for c in self._cases.values()
                if c.role == self.role and c.scope == self.scope and self._results.get(c.id)]

    def ask(self, question: str) -> Answer:
        base = Answer(status="refused", question=question, role=self.role, request_id="replay",
                      refusal_reason="replay mode only answers the example questions")
        case = self._cases.get(question.strip().lower())
        if case is None or not self._results.get(case.id):
            base.answer_text = "Replay mode only answers the example questions."
            return base
        if case.role != self.role or case.scope != self.scope:
            base.status, base.error_kind = "blocked", "E_ROLE"
            return base
        res = self._results[case.id][0]
        n = len(res["rows"])
        return Answer(status="ok", question=question, role=self.role, request_id="replay",
                      answer_text=f"{n} row(s) returned.", sql=res.get("sql", ""),
                      columns=list(res["columns"]), rows=[dict(r) for r in res["rows"]])


def _clean_cell(v):
    return scrub_narration(v) if isinstance(v, str) else v


def serialize(ans: Answer, row_limit: int = 1000) -> dict:
    """The only shape that leaves the process. Details (SQL, metric definitions, rows, chart) only for
    status ok: on failed/blocked, `ans.sql` is the last *rejected* SQL and the text embeds guardrail
    messages that can name hidden columns, so a fixed message is sent instead."""
    out: dict = {"status": ans.status, "request_id": ans.request_id, "error_kind": ans.error_kind}
    if ans.status != "ok":
        if ans.status == "refused":
            out["answer_text"] = scrub_narration(ans.answer_text)[:300]
        else:
            out["answer_text"] = GENERIC.get(ans.status, GENERIC["failed"])
        return out
    # The markdown table and the assumptions line in answer_text are rebuilt in the UI from structured
    # fields (assumptions are model-written and unscrubbed in answer_text).
    prose = [ln for ln in ans.answer_text.splitlines()
             if not ln.startswith("|") and not ln.startswith("Assumptions:")]
    chart = build_chart(ans.columns, ans.column_types, ans.rows, ans.metrics_used, row_limit=row_limit)
    out.update(
        answer_text=scrub_narration("\n".join(prose)),
        assumptions=[scrub_narration(a) for a in ans.assumptions],
        sql=ans.sql,
        metrics_used=[{k: m.get(k) for k in _DEFINITION_KEYS} for m in ans.metrics_used],
        columns=[scrub_narration(c) for c in ans.columns],
        column_types=list(ans.column_types),
        rows=[[_clean_cell(r.get(c)) for c in ans.columns] for r in ans.rows],
        chart=chart,
    )
    return out


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    model_config = {"extra": "ignore"}          # a client-supplied role/scope is ignored, not honoured


def create_app(answerer: Answerer, row_limit: int = 1000, dashboards=None) -> FastAPI:
    """`dashboards`: an `app.dashboards.DashboardService` (live mode) or None (replay: no data to show)."""
    app = FastAPI(title="Workforce Insights Copilot", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def headers(request, call_next):
        resp = await call_next(request)
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/info")
    def info():
        d = {"mode": answerer.mode, "role": answerer.role, "scope": answerer.scope}
        if hasattr(answerer, "examples"):
            d["examples"] = answerer.examples()
        return d

    @app.post("/api/ask")
    def ask(body: AskBody):        # plain def: runs in the threadpool, the model call blocks
        q = body.question.strip()
        if not q:
            raise HTTPException(422, "empty question")
        return JSONResponse(serialize(answerer.ask(q), row_limit))

    @app.get("/api/dashboards")
    def dashboard_list():
        if dashboards is None:
            return {"available": False, "dashboards": []}
        return {"available": True, "dashboards": dashboards.structure()}

    @app.get("/api/dashboards/{dashboard_id}/{tile_id}")
    def dashboard_tile(dashboard_id: str, tile_id: str):    # plain def: the query blocks
        if dashboards is None or not dashboards.has(dashboard_id, tile_id):
            raise HTTPException(404, "unknown tile")
        body = serialize(dashboards.run(dashboard_id, tile_id), row_limit)
        body["title"] = dashboards.title(dashboard_id, tile_id)
        if body["status"] != "ok":                           # the tile is not the user's question: say so plainly
            denied = body["status"] == "blocked" or body.get("error_kind") in _DENIED_KINDS
            body["answer_text"] = "Not available for this role." if denied else "This tile could not be loaded."
        return JSONResponse(body)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/dashboards")
    def dashboards_page():
        return FileResponse(STATIC / "dashboard.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def load_replay(role: str, scope: str | None) -> ReplayAnswerer:
    from eval import gold
    path = Path(__file__).resolve().parents[1] / "eval" / "gold_results.json"
    return ReplayAnswerer(role, scope, gold.load(), json.loads(path.read_text())["cases"])
