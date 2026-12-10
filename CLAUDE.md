# CLAUDE.md

Portfolio project "Workforce Insights Copilot": a governed NL→SQL analytics tool over **synthetic**
extended-workforce data (contractors, vendors, agencies) in BigQuery. `TASK.md` has the full brief and
the 8 components; this file covers what you need to work in the repo.

Git repo (default branch `main`). All data is synthetic: never add real workforce data.

## Layout

| Path | Purpose |
|---|---|
| `data_gen/generate.py` | Seeded synthetic data generator → Parquet in `data/raw/` (plants vendor drift, attrition, task archetypes). `_ground_truth.json` is for ML/eval only; never load it into BigQuery or show it to the agent |
| `pipeline/` | Component 1: raw → staging → curated (`steps.py`, `bq.py`, `dq.py`, `staging.py`, `config.py`, `run_local.py`) |
| `sql/` | `ddl/` (raw, staging, ops), `staging/` upserts, `marts/` (window functions, partitioned/clustered) |
| `airflow/` | Astro project, DAG `workforce_daily` (no schedule, triggered by hand). See `airflow/README.md` |
| `semantic/` | Component 2: YAML single source of truth (`entities`, `metrics`, `dimensions`, `joins`, `policies`, `examples`) + loader, compiler, validators, `publish.py` |
| `security/` | Component 4: injection/exfiltration corpus (`cases.yaml`) and runner (L1 scripted model, L2 guardrails bypassed on real identities, L3 live model; `nl2sql/verify_reader.py` probes each identity directly). Results in `wf_ops.security_test_results` and `docs/security/results.md` |
| `nl2sql/` | Component 3: retrieval → LLM (local Ollama) → sqlglot guardrails → dry run → execute, capped repair loop. See `nl2sql/README.md` |
| `ml/` | Component 5: task clustering, rate-card drift, forecast, dollar estimate (`assumptions.yaml`), `run.py` (BigQuery writer), `validate.py` (local, vs planted ground truth). See `docs/ml/savings.md` |
| `eval/` | Component 6: gold set (`gold.yaml`, hash-frozen), scoring (`metrics.py`), A/B stats (`stats.py`), arms (`variants.py`), error taxonomy, runner `python -m eval.run`, report `docs/eval/report.md` (findings `docs/eval/findings.md`, older runs `docs/eval/history/`). Gold snapshot: `python -m eval.validate_gold --bq` |
| `app/` | Component 7: FastAPI chat (`python -m app --role analyst`, `--replay` for canned gold results) + static Vega-Lite UI (vendored libs, strict CSP). Specs come from `nl2sql/charts.py` (deterministic, inline data only); dashboards (`app/dashboards.py`, `semantic/dashboards.yaml`) run compiled metric tiles through the same agent path. See `app/README.md` |
| `docs/` | Index in `docs/README.md`: `exec_one_pager.md`, `architecture/` (diagram + renderer), `ml/`, `security/`, `eval/` |
| `README.md` (root) | Component 8: leadership brief (one page, synthetic estimates) and the privacy/legal reviewer section |
| `tests/` | pytest, mostly offline |

BigQuery datasets (prefix `wf_`): `wf_raw`, `wf_staging`, `wf_curated`, `wf_ops`.

## Commands

```bash
source .venv/bin/activate && pip install -r requirements.txt
export GCP_PROJECT=<project>                          # required by anything touching BigQuery; also needs ADC

python data_gen/generate.py --split-daily             # generate data
python -m pipeline.run_local --init                   # create datasets/tables
python -m pipeline.run_local --date 2025-12-31 --full-history   # full load without Airflow
python -m semantic.validate                           # offline semantic-layer consistency check
python -m semantic.validate --bq                      # needs BigQuery: schema, dry runs, valid ranges
python -m nl2sql "question" --role analyst            # roles: exec | analyst | vendor_manager (--scope V001)
bash nl2sql/setup_principals.sh all                   # per-role + per-vendor service accounts (once)
export WF_ADMIN_PRINCIPALS=user:you@x.com; python -m semantic.enforce --apply   # then --check; pipeline runs it too
python -m nl2sql.verify_reader                         # probe every per-role identity directly in BigQuery
python -m security.run --layers l1,l2                 # attack suite; l3 needs Ollama; DML/DDL attacks are dry runs

python -m eval.validate_gold [--bq]                    # gold set vs guardrails; --bq writes eval/gold_results.json
python -m eval.run --local                              # offline harness check (oracle LLM); live: --variants retrieval,bypass

python -m ml.run [--dry-run | --local data/raw]       # refresh wf_curated.ml_* tables (then semantic.enforce --apply once)
python -m ml.validate --data-dir data/raw             # models vs planted ground truth (local only)
python docs/architecture/architecture.py                   # re-render docs/architecture/architecture.{png,svg} (needs `brew install graphviz`, requirements-docs.txt)
pytest                                                # offline suite
pytest tests/test_nl2sql_agent.py -k name             # single test
NL2SQL_LIVE=1 GCP_PROJECT=... pytest tests/test_nl2sql_live.py   # needs Ollama + BigQuery
cd airflow && astro dev start                         # Airflow UI (Podman, no Docker)
```

## Architecture rules

- **The semantic layer is the single source of truth.** A KPI is defined once in `semantic/metrics.yaml`; the agent,
  dashboards and validators all read it. Never hard-code a metric formula elsewhere. After changing YAML, run
  `python -m semantic.validate`, then republish descriptions with `semantic/publish.py` (marts are
  `CREATE OR REPLACE`d each run, which drops descriptions, so publish after marts are built).
- **Guardrails are defence in depth, not the security boundary.** `nl2sql/guardrails.py` checks the model's SQL before
  rewriting; real enforcement belongs at the data layer (row access policies, policy tags, read-only service
  account). Don't weaken a guardrail to make a test pass, and never rely on the prompt for access control.
- Hidden columns and denied tables must never reach the prompt (snippets are built per role) and error messages must
  not confirm a hidden column exists.
- Fatal violations (DML, forbidden source, missing row scope, infra errors) are never retried; repairable ones use
  stable `E_*` codes from `nl2sql/models.py`.
- `vendor_manager` row scope comes from the caller's trusted `--scope`, never from user text.
- Metric defaults use data-relative windows (`MAX(time_col)`), never `CURRENT_DATE()` (the feed ends 2026-01-22).
- Curated tables are refreshed in place (`DELETE` + `INSERT`, never `CREATE OR REPLACE`): replacing a table drops its row policies and policy tags. Reader principals get table-level grants only, from `semantic/enforce.py`.
- Pipeline runs must stay idempotent (re-runs replace rows, never duplicate). Prefer one `full_history` run over
  hundreds of single-day runs (BigQuery table-operation quotas).
- LLM and embeddings run locally via Ollama; only SQL goes to BigQuery.

## Config (env)

Pipeline: `GCP_PROJECT` (or `GOOGLE_CLOUD_PROJECT`), `BQ_LOCATION` (US), `BQ_DATASET_PREFIX` (`wf_`), `WF_DATA_DIR`,
`WF_SQL_DIR`. Agent: `NL2SQL_MODEL` (`qwen3.6:35b`), `NL2SQL_EMBED_MODEL`, `OLLAMA_HOST`, `NL2SQL_NUM_CTX`,
`NL2SQL_MAX_BYTES_BILLED` (1 GB), `NL2SQL_DRYRUN_MAX_BYTES` (100 MB), `NL2SQL_ROW_LIMIT`, `NL2SQL_MAX_RETRIES`,
`NL2SQL_IMPERSONATE_SA`, `NL2SQL_REQUIRE_READER_SA`. Full list in `nl2sql/config.py`.
`airflow/.env` holds local secrets/config (gitignored, template in `.env.example`); don't print or commit it.

## Status

Components 1 to 6 exist (4: per-role identities, policy tags, row policies, fail-closed audit, injection suite; see `docs/security/privacy_note.md`). Component 5 (ML for savings: clustering, drift, forecast, dollar estimate) runs as DAG task `ml` (after marts, before publish/enforce) or `python -m ml.run`. Component 6 (eval harness, A/B, error taxonomy; report in `docs/eval/report.md`) is built. Component 7 chat UI with inline Vega-Lite charts is built (`app/`; curated dashboards at `/dashboards`, defined in `semantic/dashboards.yaml`). Component 8 is built: `docs/exec_one_pager.md` (leadership brief) and the privacy/legal section of the root `README.md`; `tests/test_exec_docs.py` fails when their figures drift from `docs/ml/results.md`, `docs/eval/report.md` and `docs/security/results.md`, so re-check the brief after any `ml.run`, `eval.run` or `security.run`. Architecture diagram: `docs/architecture/README.md`; one-command demo: `bash scripts/demo.sh` (replay mode). Known gaps are listed in `nl2sql/README.md`
("Known limits").
