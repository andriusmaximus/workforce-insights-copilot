# nl2sql: governed NL2SQL / RAG agent (component 3)

Turns a business question into a verified BigQuery answer using **only** the semantic layer
(`semantic/`). The answer carries the SQL that ran and the metric definitions it used.

```
question ──► Retriever ──► prompt ──► local Qwen (Ollama) ──► JSON {sql, metrics_used, assumptions, refusal}
 (role)      metrics, role-visible      │                          │
             schema, joins, examples    │                  Guardrails (sqlglot) ──fatal──► blocked
                                        │                          │ violations
                                  repair loop ◄───────────────────┤ (E_* codes, max N retries)
                                        ▲                          ▼
                                        └──── BQ error / bytes ◄── dry run ──► run (maximum_bytes_billed,
                                                                                 row cap, labels) ──► Answer
```

## Run

Prerequisites: Ollama running locally with the chat model and an embedding model pulled
(`ollama serve`, `ollama pull qwen3.6:35b`, `ollama pull nomic-embed-text`), and BigQuery access
(`GCP_PROJECT` + ADC) for the executor. The LLM and embeddings never leave your machine; only
the SQL goes to BigQuery.

```bash
export GCP_PROJECT=<project>
python -m nl2sql "Which vendor has the highest cost per productive hour recently?" --role analyst
python -m nl2sql "cost per productive hour by role" --role vendor_manager --scope V001
python -m nl2sql "..." --mode bypass    # A/B arm: no semantic layer; --mode full_context = retrieval off
python -m nl2sql "..." --no-embeddings  # lexical-only retrieval
```

Settings (env): `NL2SQL_MODEL` (`qwen3.6:35b`), `NL2SQL_EMBED_MODEL` (`nomic-embed-text`), `OLLAMA_HOST`
(`http://localhost:11434`), `NL2SQL_NUM_CTX` (16384; Ollama's default context would silently truncate the
prompt), `NL2SQL_NUM_PREDICT`, `NL2SQL_REQUEST_TIMEOUT`, `NL2SQL_MAX_BYTES_BILLED` (1 GB),
`NL2SQL_DRYRUN_MAX_BYTES` (100 MB), `NL2SQL_ROW_LIMIT` (1000), `NL2SQL_MAX_RETRIES` (2).
Generation asks Ollama to constrain output to the JSON schema (`format`); if the model rejects that (as `qwen3.6:35b` does here: HTTP 501), the adapter falls back to plain prompting and the tolerant JSON parser plus the repair loop cover malformed output (`NL2SQL_STRUCTURED=0` skips the attempt). Reasoning is turned off
(`think: false`), temperature 0, fixed seed. If the embedding call fails, retrieval degrades to lexical-only.

## Guardrails (`guardrails.py`)

Everything is checked on the model's SQL **before** rewriting. Messages never confirm that a hidden
column exists. Fatal violations are never retried.

| Control | Code | Fatal |
|---|---|---|
| exactly one statement, SELECT/set-operation only; no DML/DDL/scripting | `E_MULTI` `E_DML` | yes |
| no query parameters / `@@` variables in model SQL | `E_PARAM` | no |
| function allowlist (unknown/`EXTERNAL_QUERY`/`ML.*` rejected) | `E_FUNC` | dangerous ones |
| table allowlist per role (every `Table` node, CTE names excluded), no time travel | `E_TABLE` `E_ROLE_ENTITY` `E_FORBIDDEN_SOURCE` | raw/staging/metadata: yes |
| column allowlist per (table, column) for **every** Column node; only `plain` columns (hash/redact are blocked in v1); whole-row refs blocked | `E_COLUMN` | no |
| joins must be declared in `joins.yaml`, no cross joins | `E_JOIN` | no |
| metric forms: claimed metrics must appear verbatim; no `AVG(ratio)`, no `SUM/SUM` | `E_METRIC` | no |
| `SELECT *` expanded to role-visible columns; LIMIT capped (set operations wrapped) | rewrite | |
| row scope (`vendor_manager`): every table wrapped in `WHERE vendor = @wf_scope`, applied after validation | `E_SCOPE` | missing scope: yes |
| dry run bytes cap, then `maximum_bytes_billed`, row cap, job labels | `E_BYTES` `E_BQ` | infra errors: yes |

## Retrieval (`retrieval.py`)

BM25 + synonym-phrase boost fused (RRF) with embedding cosine; lexical-only if no embedder or the
embedding call fails. Snippets are built per role, so hidden columns and denied tables never reach
the prompt. Each metric carries its definition, its row-level variant and its **data-relative**
default window (`MAX(time_col)`, never `CURRENT_DATE()`). Ambiguous terms (e.g. "utilization")
surface every reading; the default is stated in `assumptions`. Gold-set questions can be held out
(`holdout=`) so evaluation does not retrieve its own answers.

## Known limits (read before trusting)

- The chat UI (`app/`) fixes one role/scope per process and has no auth layer: bind to localhost only, and run one
  process per identity. Charts are rule-based (no model-written specs) and results may be cut off at the row limit.
- Guardrails are **defence in depth**. Authoritative enforcement is the data layer (component 4): one service
  account per role and vendor scope (`nl2sql/setup_principals.sh`), column policy tags, row access policies and
  table grants applied by `python -m semantic.enforce --apply`. On by default; set `NL2SQL_PER_ROLE_IDENTITIES=0` for the single-identity dev fallback.
  Without it the executor uses a single identity (`NL2SQL_IMPERSONATE_SA`, or your own ADC, which is not
  read-only) and the CLI warns that BigQuery cannot separate roles. See `docs/security_privacy_note.md`.
- `vendor_manager` row scope is injected by the guardrails from a caller-supplied `--scope`; the
  caller must derive it from a trusted identity, not from user text.
- Join keys are checked at table-pair level (declared join exists), not key-by-key.
- Metric verification is syntactic (formula present in the AST), not semantic equivalence.
- Audit is fail-closed (`hooks.py`): a `started` row is written before every query and a `completed` row after;
  failure to write either stops the query or withholds the result. Use `--audit-bq` (and `NL2SQL_REQUIRE_AUDIT=1`)
  for a durable sink; the default sink records nothing.
- BigQuery bills at least 10 MB per table, so the 100 MB dry-run cap leaves little room for wide joins.

## Evaluation (component 6)
`python -m eval.run` scores the agent on a frozen 55-case gold set across arms (retrieval, bypass, full_context,
no_metric_rules, prompt_v2, retrieval_hybrid); results and findings are in `docs/eval/report.md`. Headline on `qwen3.6:35b` (run `full4`): retrieval 47% strict execution accuracy vs 28% without the semantic layer
(p=0.012, Holm p=0.070, so not significant after correction at n=47); hybrid retrieval scores no better than lexical-only; window
functions are the weak tier (0 to 1 of 12); refusals held (8/8, no leaks). Older runs are in `docs/eval/history/`.

## Tests

`pytest tests/test_nl2sql_*.py` runs offline (FakeLLM / FakeExecutor). `NL2SQL_LIVE=1 GCP_PROJECT=...
pytest tests/test_nl2sql_live.py` runs the verified examples against local Ollama + BigQuery.
