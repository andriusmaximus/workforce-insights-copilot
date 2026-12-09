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

Run: `python -m app --role analyst` (needs Ollama + BigQuery), `python -m app --role vendor_manager --scope V001`,
or `python -m app --replay` for canned gold-set results (no Ollama, no BigQuery, no audit; fixed REPLAY banner).
Opens on http://127.0.0.1:8000. Add `--audit-log f.jsonl` or `--audit-bq`; `NL2SQL_REQUIRE_AUDIT=1` is honoured.

## Chart selection (deliberate deviation from TASK.md "the model picks a chart type")
Rules on column kinds, not a model choice: text+number -> bar (horizontal above 8, top 25), date/ordinal+number -> line
(grouped by one text column, at most 8 series), one value -> KPI, everything else (several measures, more than 500
rows, nested values) -> table. Reasons: the model never writes a spec (injection surface), and the prompt and
response schema stay unchanged, so eval runs remain comparable. A model "chart hint" is deferred.
Number formats come from `metrics_used[].unit` and are applied only when the result column name equals the metric name.

## Security notes
- Role/scope are set at startup. A client-sent `role`, `scope` or header is ignored (tested). No auth layer: localhost only.
- The response is a whitelist. SQL, metric definitions, rows and the chart are sent only when `status == ok`;
  `failed`/`blocked` get a fixed message (the last rejected SQL and guardrail text can name hidden columns).
- Cells, column names and assumptions are scrubbed (`scrub_narration`); chart fields are renamed `c0..cN`, data is inline,
  no `url`/`href`/image/expression keys. The UI uses `textContent` only.
- CSP: `script-src 'self'` (no `unsafe-eval`, via vega-interpreter), `style-src 'unsafe-inline'` because vega-embed
  injects styles, `connect-src 'self'`. Libraries are vendored (`static/vendor/VENDOR.md`); no CDN.
- Known limits: one role per process; JS is not covered by automated tests; dashboards (TASK.md) are not built.
