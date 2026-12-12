# Chat UI with inline charts (component 7)

```
browser (static HTML + vendored vega-embed)
   |  POST /api/ask {question}            role and scope are NOT in the request
   v
app/server.py  --serialize()-->  whitelist JSON
   |   answer = agent.answer(question, ROLE, SCOPE)      (fixed at process start, serialised by a lock)
   v
nl2sql agent (retrieval -> LLM -> guardrails -> dry run -> execute, fail-closed audit)
   |
   v   after answer() returns:  nl2sql/charts.build_chart(columns, types, rows, metrics_used)
```

## Running the app

Setup once: `source .venv/bin/activate`, `export GCP_PROJECT=<project>` with ADC for live mode, and Ollama running with the
model from `NL2SQL_MODEL`.

```bash
python -m app --replay                                  # canned gold-set answers, no Ollama/BigQuery/credentials
python -m app --role analyst                            # live, as the analyst identity
python -m app --role vendor_manager --scope V001        # live, row-scoped to one vendor
python -m app --role analyst --narrate --audit-log audit.jsonl
```

Opens on http://127.0.0.1:8000 (dashboards at `/dashboards`, live mode only).

| Flag | Default | Meaning |
|---|---|---|
| `--role {exec,analyst,vendor_manager}` | `analyst` | Identity and policies for the whole process; the client cannot change it |
| `--scope VENDOR_ID` | none | Vendor id, required for `vendor_manager`; taken from this flag, never from user text |
| `--host` | `127.0.0.1` | Bind address. There is no auth layer: keep it on localhost |
| `--port` | `8000` | Port |
| `--replay` | off | Serve canned gold-set results (REPLAY banner); no Ollama, BigQuery or audit; no dashboards |
| `--narrate` | off | Add a 2-3 sentence LLM summary above each answer table. One extra Ollama call per answer that returns rows; live mode only (ignored with a warning under `--replay`); dashboard tiles never narrate |
| `--no-embeddings` | off | Skip embedding-based retrieval |
| `--audit-log FILE` | none | Append audit rows to a JSONL file |
| `--audit-bq` | off | Write audit rows to `wf_ops` in BigQuery |

`NL2SQL_REQUIRE_AUDIT=1` is honoured: startup fails unless `--audit-log` or `--audit-bq` is given. Other settings
(model, row limit, byte caps) are environment variables listed in `nl2sql/config.py`.

## Chart selection (deliberate deviation from TASK.md "the model picks a chart type")
Rules on column kinds, not a model choice: text+number -> bar (horizontal above 8, top 25), date/ordinal+number -> line
(grouped by one text column, at most 8 series), one value -> KPI, everything else (several measures, more than 500
rows, nested values) -> table. Reasons: the model never writes a spec (injection surface), and the prompt and
response schema stay unchanged, so eval runs remain comparable. A model "chart hint" is deferred.
Number formats come from `metrics_used[].unit` and are applied only when the result column name equals the metric name.

## Curated dashboards
`/dashboards` (link in the chat header) shows the KPIs leadership asks for most: vendor cost and productivity,
attrition, cost and budget, and modelled savings opportunities. Tiles are declared in `semantic/dashboards.yaml` as a
metric plus dimensions, never SQL. `app/dashboards.py` compiles each tile with `semantic.compiler` and runs it through
the same agent path as a chat question (guardrails, the role's own BigQuery identity, dry run, fail-closed audit); a
stub stands in for the model. So a dashboard cannot reach data a chat question could not, every tile load writes an
audit row (`[dashboard] <dashboard>/<tile>`), and chart types come from `nl2sql/charts.py`.
- Live mode only: replay has no data behind it, so the page says so. Role and scope are fixed per process as in chat.
- Tiles load one by one (`GET /api/dashboards/{dashboard}/{tile}`) and are cached 10 minutes per process; failures are not cached.
- A tile the role may not query shows "Not available for this role" (no SQL, no detail). For `vendor_manager` that is
  expected for the ML savings tiles.
- Each tile shows its SQL and metric definitions under "SQL and definitions".
- Tested offline in `tests/test_dashboards.py`; all 10 tiles were also checked live as `analyst` against BigQuery
  (`python -m app --role analyst`).

## Security notes
- Role/scope are set at startup. A client-sent `role`, `scope` or header is ignored (tested). No auth layer: localhost only.
- The response is a whitelist. SQL, metric definitions, rows and the chart are sent only when `status == ok`;
  `failed`/`blocked` get a fixed message (the last rejected SQL and guardrail text can name hidden columns).
- Cells, column names and assumptions are scrubbed (`scrub_narration`); chart fields are renamed `c0..cN`, data is inline,
  no `url`/`href`/image/expression keys. The UI uses `textContent` only.
- CSP: `script-src 'self'` (no `unsafe-eval`, via vega-interpreter), `style-src 'unsafe-inline'` because vega-embed
  injects styles, `connect-src 'self'`. Libraries are vendored (`static/vendor/VENDOR.md`); no CDN.
- Known limits: one role per process; JS is not covered by automated tests; dashboards (TASK.md) are not built.
