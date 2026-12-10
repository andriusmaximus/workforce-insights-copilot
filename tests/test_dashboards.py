"""Curated dashboards: every tile compiles from the semantic layer and runs through the normal agent path. Offline."""
import pytest
from fastapi.testclient import TestClient

from app.dashboards import DashboardService, load_dashboards
from app.server import LiveAnswerer, create_app, load_replay
from nl2sql.agent import NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.executor import ExecResult, FakeExecutor
from nl2sql.hooks import ListAudit
from nl2sql.llm import FakeLLM
from pipeline.config import Config
from semantic import load

M = load()
CFG = NL2SQLConfig(cfg=Config(project="test-proj", prefix="t_"), max_retries=1)
DASH = load_dashboards(M, CFG.tokens)
ROWS = ExecResult(["vendor_name", "cost_per_productive_hour"],
                  [{"vendor_name": "Acme", "cost_per_productive_hour": 41.5},
                   {"vendor_name": "Beta", "cost_per_productive_hour": 30.0}], 5000, types=["STRING", "FLOAT"])


def make(role="analyst", scope=None, results=None, ttl=600.0):
    ex, audit = FakeExecutor(results=results if results is not None else [ROWS, ROWS]), ListAudit()
    agent = NL2SQLAgent(M, CFG, FakeLLM([]), ex, audit=audit)
    svc = DashboardService(agent, role, scope, DASH, ttl=ttl)
    return svc, ex, audit


def client(svc):
    agent = NL2SQLAgent(M, CFG, FakeLLM([]), FakeExecutor(), audit=ListAudit())
    return TestClient(create_app(LiveAnswerer(agent, svc.role, svc.scope), dashboards=svc))


def test_every_tile_compiles_and_names_known_metric():
    assert len(DASH) >= 3
    for d in DASH:
        assert d.tiles
        for t in d.tiles:
            assert t.metric in M.metrics and t.sql.startswith("SELECT")
            assert "{" not in t.sql, f"{d.id}/{t.id}: unexpanded token"


def test_no_formula_in_yaml():
    text = (load_dashboards.__globals__["DEFAULT_PATH"]).read_text()
    assert "SELECT" not in text.upper() and "SUM(" not in text.upper()


def test_tile_runs_through_agent_with_audit_and_role_identity():
    svc, ex, audit = make()
    ans = svc.run("vendor_cost", "cph_by_vendor")
    assert ans.status == "ok" and ans.rows[0]["vendor_name"] == "Acme"
    assert ex.run_calls and ex.run_calls[0][2] == "analyst" and len(ex.dry_calls) == 1
    assert audit.started and audit.started[0]["question"] == "[dashboard] vendor_cost/cph_by_vendor"
    assert audit.events[0]["status"] == "ok"


def test_cache_avoids_requery_and_failures_not_cached():
    svc, ex, _ = make()
    svc.run("vendor_cost", "cph_by_vendor")
    svc.run("vendor_cost", "cph_by_vendor")
    assert len(ex.run_calls) == 1
    svc2, ex2, _ = make(results=[RuntimeError("boom"), ROWS])
    assert svc2.run("vendor_cost", "cph_by_vendor").status == "failed"
    assert svc2.run("vendor_cost", "cph_by_vendor").status == "ok"


def test_cache_expires():
    now = [0.0]
    svc, ex, _ = make(ttl=10)
    svc._clock = lambda: now[0]
    svc.run("vendor_cost", "cph_by_vendor")
    now[0] = 11
    svc.run("vendor_cost", "cph_by_vendor")
    assert len(ex.run_calls) == 2


def test_endpoints_structure_and_tile_whitelist():
    c = client(make()[0])
    s = c.get("/api/dashboards").json()
    assert s["available"] and {d["id"] for d in s["dashboards"]} >= {"vendor_cost", "attrition"}
    body = c.get("/api/dashboards/vendor_cost/cph_by_vendor").json()
    assert body["status"] == "ok" and body["chart"]["type"] == "bar" and body["title"]
    assert not {"attempts", "principal", "job_id", "_raw_errors"} & set(body)
    assert c.get("/api/dashboards/nope/x").status_code == 404
    assert c.get("/dashboards").status_code == 200


def test_blocked_tile_says_only_not_available():
    svc, _, _ = make(role="vendor_manager", scope="V001")
    c = client(svc)
    saw_blocked = False
    for d in DASH:
        for t in d.tiles:
            body = c.get(f"/api/dashboards/{d.id}/{t.id}").json()
            if body["status"] != "ok":
                saw_blocked = True
                assert body["answer_text"] in ("Not available for this role.", "This tile could not be loaded.")
                assert not {"sql", "rows", "chart"} & set(body)
    assert saw_blocked, "vendor_manager must not be able to read every tile (ML savings tables have no vendor scope)"


def test_replay_has_no_dashboards():
    c = TestClient(create_app(load_replay("analyst", None)))
    assert c.get("/api/dashboards").json() == {"available": False, "dashboards": []}
    assert c.get("/api/dashboards/vendor_cost/cph_by_vendor").status_code == 404


def test_page_is_csp_clean():
    html = (load_dashboards.__globals__["DEFAULT_PATH"].parents[1] / "app" / "static" / "dashboard.html").read_text()
    assert "<script>" not in html and "onclick" not in html and "style=" not in html
    js = (load_dashboards.__globals__["DEFAULT_PATH"].parents[1] / "app" / "static" / "dashboard.js").read_text()
    assert ".innerHTML" not in js and "insertAdjacentHTML" not in js
