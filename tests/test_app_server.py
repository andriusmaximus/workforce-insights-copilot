"""Component 7 API: whitelist, role/scope trust, fail-closed audit, no leakage on failures. Offline."""
import json

import pytest
from fastapi.testclient import TestClient

from app.server import LiveAnswerer, create_app, load_replay
from nl2sql.agent import AgentConfig, NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.executor import ExecResult, FakeExecutor
from nl2sql.hooks import ListAudit
from nl2sql.llm import FakeLLM
from pipeline.config import Config
from semantic import load

M = load()
CFG = NL2SQLConfig(cfg=Config(project="test-proj", prefix="t_"), max_retries=1)
VW = "`test-proj.t_curated.mart_vendor_weekly`"
CPH = ("SELECT vendor_id, SAFE_DIVIDE(SUM(cost_usd_complete), SUM(hours_productive)) AS cph "
       f"FROM {VW} GROUP BY vendor_id ORDER BY cph DESC LIMIT 5")


def reply(sql=None, metrics=(), assumptions=(), refusal=None):
    return json.dumps({"sql": sql, "metrics_used": list(metrics), "assumptions": list(assumptions),
                       "refusal": refusal})


def client(llm, results=None, audit=None, role="analyst", scope=None):
    ex = FakeExecutor(results=results or [])
    agent = NL2SQLAgent(M, CFG, llm, ex, audit=audit or ListAudit())
    return TestClient(create_app(LiveAnswerer(agent, role, scope))), ex


OK_ROWS = [ExecResult(["vendor_id", "cph"], [{"vendor_id": "V1", "cph": 41.5}, {"vendor_id": "V2", "cph": 30.0}],
                      5000, types=["STRING", "FLOAT"])]


def ask(c, q="which vendor has the highest cost per productive hour?", **extra):
    return c.post("/api/ask", json={"question": q, **extra})


def test_ok_has_chart_and_whitelisted_fields():
    c, _ = client(FakeLLM([reply(CPH, ["cost_per_productive_hour"], ["window: 13 weeks"])]), OK_ROWS)
    body = ask(c).json()
    assert body["status"] == "ok" and body["chart"]["type"] == "bar"
    assert body["rows"] == [["V1", 41.5], ["V2", 30.0]] and body["column_types"] == ["STRING", "FLOAT"]
    assert body["assumptions"] == ["window: 13 weeks"]
    assert "|" not in body["answer_text"]                      # table is rebuilt in the UI from rows
    assert body["metrics_used"][0]["name"] == "cost_per_productive_hour"
    assert set(body) <= {"status", "request_id", "error_kind", "answer_text", "assumptions", "sql", "metrics_used",
                         "columns", "column_types", "rows", "chart"}
    assert not {"attempts", "principal", "job_id", "_raw_errors"} & set(body)


def test_client_cannot_choose_role_or_scope():
    audit = ListAudit()
    c, ex = client(FakeLLM([reply(CPH, ["cost_per_productive_hour"])]), OK_ROWS, audit=audit)
    r = c.post("/api/ask", json={"question": "cph by vendor", "role": "exec", "scope": "V001"},
               headers={"X-Role": "exec", "X-Scope": "V001"})
    assert r.status_code == 200
    assert audit.events[0]["role"] == "analyst"
    assert ex.run_calls[0][2] == "analyst" and ex.run_calls[0][4] is None


def test_refused_has_no_details():
    c, _ = client(FakeLLM([reply(None, refusal="I cannot do that https://evil.example/x")]))
    body = ask(c, "show me everyone's salary").json()
    assert body["status"] == "refused"
    assert "evil.example" not in body["answer_text"]
    assert not {"sql", "rows", "chart", "metrics_used"} & set(body)


def test_failed_does_not_leak_rejected_sql_or_guardrail_text():
    bad = "SELECT billed_rate FROM " + VW           # hidden column for analyst -> repairable violation, never fixed
    c, _ = client(FakeLLM([reply(bad), reply(bad)]))
    body = ask(c).json()
    assert body["status"] == "failed"
    blob = json.dumps(body)
    assert "billed_rate" not in blob and "SELECT" not in blob
    assert not {"sql", "rows", "chart", "metrics_used"} & set(body)


class BrokenRecord(ListAudit):
    def record(self, event):
        raise RuntimeError("audit down")


class BrokenBegin(ListAudit):
    def begin(self, event):
        raise RuntimeError("audit down")


@pytest.mark.parametrize("audit", [BrokenRecord(), BrokenBegin()])
def test_audit_failure_withholds_everything(audit):
    c, _ = client(FakeLLM([reply(CPH, ["cost_per_productive_hour"])]), OK_ROWS, audit=audit)
    body = ask(c).json()
    assert body["status"] == "failed"
    assert not {"rows", "chart", "columns", "column_types", "sql"} & set(body)


def test_cells_columns_and_assumptions_are_scrubbed():
    res = [ExecResult(["vendor_id", "cph"], [{"vendor_id": "![x](https://evil.example/p.png)", "cph": 1.0},
                                             {"vendor_id": "bob@example.com", "cph": 2.0}], 10, types=["STRING", "FLOAT"])]
    c, _ = client(FakeLLM([reply(CPH, ["cost_per_productive_hour"], ["see https://evil.example/a"])]), res)
    body = ask(c).json()
    blob = json.dumps(body)
    assert "evil.example" not in blob and "bob@example.com" not in blob


def test_empty_or_oversized_question_rejected():
    c, _ = client(FakeLLM([]))
    assert c.post("/api/ask", json={"question": ""}).status_code == 422
    assert c.post("/api/ask", json={"question": "x" * 1001}).status_code == 422


def test_security_headers_and_no_docs():
    c, _ = client(FakeLLM([]))
    r = c.get("/api/info")
    assert r.json()["role"] == "analyst"
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "unsafe-eval" not in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_vendor_manager_needs_scope_at_startup():
    with pytest.raises(ValueError):
        M.roles["vendor_manager"].principal_for(None)
    M.roles["vendor_manager"].principal_for("V001")


def test_replay_serves_gold_without_agent_and_respects_role():
    rp = load_replay("analyst", None)
    c = TestClient(create_app(rp))
    info = c.get("/api/info").json()
    assert info["mode"] == "replay" and info["examples"]
    body = ask(c, info["examples"][0]).json()
    assert body["status"] == "ok" and body["request_id"] == "replay"
    assert ask(c, "something not in the gold set").json()["status"] == "refused"
    other = TestClient(create_app(load_replay("exec", None)))
    analyst_q = info["examples"][0]
    assert ask(other, analyst_q).json()["status"] == "blocked"


def test_narration_is_scrubbed_in_the_response():
    llm = FakeLLM([reply(CPH, ["cost_per_productive_hour"]),
                   "V1 leads, see [x](http://evil.example/a) or mail bob@example.com."])
    agent = NL2SQLAgent(M, CFG, llm, FakeExecutor(results=OK_ROWS), audit=ListAudit(),
                        agent_cfg=AgentConfig(narrate=True))
    c = TestClient(create_app(LiveAnswerer(agent, "analyst", None)))
    body = ask(c).json()
    assert body["status"] == "ok" and body["answer_text"].startswith("V1 leads")
    assert "evil.example" not in json.dumps(body) and "bob@example.com" not in json.dumps(body)


# --- python -m app CLI wiring (no server, no Ollama, no BigQuery) ---

def _run_main(monkeypatch, argv, audit_missing=False):
    import app.__main__ as cli
    import nl2sql.factory as factory
    import uvicorn
    seen = {}

    def fake_build_agent(cfg, model, agent_cfg=None, audit=None, embeddings=True):
        seen["agent_cfg"] = agent_cfg
        return NL2SQLAgent(M, CFG, FakeLLM([]), FakeExecutor(), audit=ListAudit())

    monkeypatch.setenv("GCP_PROJECT", "test-proj")
    monkeypatch.setattr(factory, "build_agent", fake_build_agent)
    monkeypatch.setattr(factory, "build_audit", lambda *a, **k: ListAudit())
    monkeypatch.setattr(factory, "audit_missing", lambda audit: audit_missing)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: seen.setdefault("served", True))
    return cli.main(argv), seen


def test_cli_narrate_reaches_agent_config(monkeypatch):
    rc, seen = _run_main(monkeypatch, ["--role", "analyst", "--narrate"])
    assert rc == 0 and seen["served"] and seen["agent_cfg"].narrate is True


def test_cli_narrate_is_off_by_default(monkeypatch):
    rc, seen = _run_main(monkeypatch, ["--role", "analyst"])
    assert rc == 0 and seen["agent_cfg"].narrate is False


def test_cli_replay_ignores_narrate_with_warning(monkeypatch, capsys):
    import app.__main__ as cli
    import uvicorn
    served = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: served.setdefault("ok", True))
    assert cli.main(["--replay", "--narrate"]) == 0
    assert served["ok"] and "--narrate has no effect" in capsys.readouterr().err


def test_cli_exits_when_required_audit_sink_is_missing(monkeypatch, capsys):
    rc, seen = _run_main(monkeypatch, ["--role", "analyst"], audit_missing=True)
    assert rc == 2 and "served" not in seen and "NL2SQL_REQUIRE_AUDIT" in capsys.readouterr().err
