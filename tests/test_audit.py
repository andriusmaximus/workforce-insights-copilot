"""Fail-closed audit, per-role identity in the audit trail, and sanitised data-layer denials. Offline."""
import dataclasses
import json
from dataclasses import asdict

import pytest
from google.api_core import exceptions as gex

from nl2sql.agent import AgentConfig, NL2SQLAgent
from nl2sql.config import NL2SQLConfig
from nl2sql.executor import BigQueryExecutor, ExecError, ExecResult, FakeExecutor
from nl2sql.hooks import BigQueryAudit, ListAudit, audit_row
from nl2sql.llm import FakeLLM
from nl2sql.models import E_ACCESS, E_AUDIT, E_INFRA, E_SCOPE
from pipeline.config import Config
from semantic import load
from tests.test_nl2sql_agent import TS, VW, reply

M = load()
CFG = NL2SQLConfig(cfg=Config(project="test-proj", prefix="t_"), max_retries=1)
OK_SQL = f"SELECT vendor_id FROM {VW}"
OK = reply(OK_SQL)


def agent(llm, ex=None, audit=None, cfg=CFG, **kw):
    ex = ex or FakeExecutor(results=[ExecResult(["vendor_id"], [{"vendor_id": "V001"}], 10, job_id="job-1")])
    audit = audit if audit is not None else ListAudit()
    return NL2SQLAgent(M, cfg, llm, ex, audit=audit, **kw), ex, audit


def test_started_record_is_written_before_the_query_runs():
    seen = {}

    class Sink(ListAudit):
        def begin(self, event):
            seen["run_calls_at_begin"] = len(ex.run_calls)
            super().begin(event)

    a, ex, audit = agent(FakeLLM([OK]), audit=Sink())
    r = a.answer("vendors", "analyst")
    assert r.status == "ok" and seen["run_calls_at_begin"] == 0
    s = audit.started[0]
    assert s["phase"] == "started" and s["executed_sql"] == r.sql and s["role"] == "analyst"
    done = audit.events[0]
    assert done["phase"] == "completed" and done["bq_job_id"] == "job-1" and done["rows_returned"] == 1


def test_if_the_started_record_cannot_be_written_the_query_never_runs():
    class Down(ListAudit):
        def begin(self, event):
            raise RuntimeError("audit store unavailable")

    a, ex, _ = agent(FakeLLM([OK]), audit=Down())
    r = a.answer("vendors", "analyst")
    assert r.status == "failed" and r.error_kind == E_AUDIT
    assert not ex.run_calls and r.rows == []


def test_if_the_final_record_cannot_be_written_the_result_is_withheld():
    class Down(ListAudit):
        def record(self, event):
            raise RuntimeError("audit store unavailable")

    a, ex, _ = agent(FakeLLM([OK]), audit=Down())
    r = a.answer("vendors", "analyst")
    assert ex.run_calls                                   # the query ran, but nothing leaves
    assert r.status == "failed" and r.error_kind == E_AUDIT
    assert r.rows == [] and r.columns == [] and r.sql == "" and r.metrics_used == []
    assert "V001" not in json.dumps(asdict(r), default=str)


def test_an_exception_after_rows_were_set_does_not_leak_them():
    class NarrateBoom(FakeLLM):
        def generate(self, system, user, schema=None):
            if "Summarise" in system:
                raise TimeoutError("narrate failed")
            return super().generate(system, user, schema)

    a, _, _ = agent(NarrateBoom([OK]), agent_cfg=AgentConfig(narrate=True))
    r = a.answer("vendors", "analyst")
    assert r.status == "failed" and r.error_kind == E_INFRA
    assert r.rows == [] and "V001" not in json.dumps(asdict(r), default=str)


def test_data_layer_denial_is_blocked_sanitised_and_only_audited_raw():
    secret = 'User has neither fine-grained reader nor masked get permission ... policy tag "x : confidential" on column t.cost_usd'
    ex = FakeExecutor(results=[ExecError(E_ACCESS, "the data layer denied access", False, raw=secret)])
    a, _, audit = agent(FakeLLM([OK]), ex)
    r = a.answer("vendors", "analyst")
    assert r.status == "blocked" and r.error_kind == E_ACCESS
    assert "cost_usd" not in json.dumps(asdict(r), default=str) and "cost_usd" not in r.answer_text
    assert any("cost_usd" in e for e in audit.events[0]["raw_errors"])       # restricted record keeps it


def test_backend_forbidden_is_mapped_to_e_access_without_the_column_name():
    ex = gex.Forbidden('Access Denied: ... policy tag "t : confidential" on column p.d.t.cost_usd.')
    err = BigQueryExecutor._wrap(ex)
    assert err.code == E_ACCESS and not err.repairable
    assert "cost_usd" not in err.message and "cost_usd" in err.raw
    dml = BigQueryExecutor._wrap(gex.BadRequest("User does not have full access for table x due to row access policies."))
    assert dml.code == E_ACCESS
    assert BigQueryExecutor._wrap(gex.BadRequest("Unrecognized name: foo")).repairable      # ordinary SQL errors still repair


@pytest.mark.parametrize("scope", ["V001'; DROP TABLE x", "v001", "V1", "ALL"])
def test_invalid_scope_never_reaches_the_executor(scope):
    a, ex, audit = agent(FakeLLM([reply(f"SELECT vendor_id FROM {TS}")]))
    r = a.answer("vendors", "vendor_manager", vendor_scope=scope)
    assert r.status == "blocked" and r.error_kind == E_SCOPE
    assert not ex.dry_calls and not ex.run_calls and audit.events[0]["status"] == "blocked"


def test_scope_is_passed_to_the_executor_and_principal_is_audited():
    cfg = dataclasses.replace(CFG, per_role_identities=True)
    a, ex, audit = agent(FakeLLM([reply(f"SELECT vendor_id FROM {TS}")]), cfg=cfg)
    r = a.answer("vendors", "vendor_manager", vendor_scope="V001")
    assert r.status == "ok" and r.principal == "nl2sql-vm-v001"
    assert ex.dry_calls[0][-1] == "V001" and ex.run_calls[0][-1] == "V001"
    assert audit.started[0]["principal"] == "nl2sql-vm-v001" and audit.events[0]["vendor_scope"] == "V001"


def test_without_per_role_identities_the_audit_says_so():
    a, _, audit = agent(FakeLLM([OK]))
    assert a.answer("vendors", "analyst").principal == "caller-adc"


def test_refusals_and_blocks_are_audited_even_though_nothing_ran():
    a, ex, audit = agent(FakeLLM([reply("DROP TABLE x")]))
    r = a.answer("drop it", "analyst")
    assert r.status == "blocked" and not audit.started and audit.events[0]["status"] == "blocked"


def test_audit_row_maps_columns_and_keeps_extras_in_detail():
    row = audit_row({"ts": "2026-01-01T00:00:00Z", "request_id": "r", "phase": "completed", "role": "analyst",
                     "question": "q", "raw_errors": ["a"], "attempts": [{"sql": "x"}]})
    assert row["raw_errors"] == '["a"]' and len(row["question_sha256"]) == 64
    assert json.loads(row["detail"]) == {"attempts": [{"sql": "x"}]}
    assert row["principal"] is None


def test_bigquery_audit_raises_on_row_errors_because_insert_does_not():
    class C:
        def __init__(self, errors):
            self.errors, self.rows = errors, []

        def insert_rows_json(self, table, rows):
            self.rows += rows
            return self.errors

    ok = C([])
    BigQueryAudit(ok, "p.ops.nl2sql_audit").begin({"request_id": "r"})
    assert ok.rows
    with pytest.raises(RuntimeError):
        BigQueryAudit(C([{"index": 0, "errors": ["bad"]}]), "p.ops.nl2sql_audit").record({"request_id": "r"})
