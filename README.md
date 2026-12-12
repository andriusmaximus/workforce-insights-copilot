# Workforce Insights Copilot

A governed natural-language-to-SQL analytics tool over **synthetic** extended-workforce data (contractors, vendors,
agencies) in BigQuery. It answers leadership questions with the SQL and metric definitions shown, enforces access by
role at the data layer, reports its own accuracy, and estimates automation and cost-saving opportunities with ML.

**All data is synthetic**, produced by `data_gen/generate.py`. No real workforce data is, or should ever be, loaded.
Every dollar figure in this repository is a modelled estimate built on stated assumptions, not a measurement.

Start here:

| For | Read |
|---|---|
| Leadership | [`docs/exec_one_pager.md`](docs/exec_one_pager.md) |
| Privacy and legal review | the section below, then [`docs/security/privacy_note.md`](docs/security/privacy_note.md) |
| Accuracy | [`docs/eval/report.md`](docs/eval/report.md), [`docs/eval/findings.md`](docs/eval/findings.md) |
| Savings model | [`docs/ml/savings.md`](docs/ml/savings.md) |
| Setup, commands, architecture rules | [`CLAUDE.md`](CLAUDE.md) (commands are kept there only) |

## Architecture sketch

```
browser (static HTML + Vega-Lite)  ->  app/server.py  ->  nl2sql agent
  question only; role and scope are fixed at process start, never sent by the client
nl2sql agent: retrieval (semantic layer) -> local LLM -> SQL guardrails -> dry run -> execute as the role's own
  BigQuery identity -> chart (rule-based) -> fail-closed audit row
BigQuery: wf_raw -> wf_staging -> wf_curated (marts, ML tables), wf_ops (audit, test results)
```

Full diagram: [`docs/architecture/README.md`](docs/architecture/README.md).

## One-command demo

```bash
bash scripts/demo.sh            # then open http://127.0.0.1:8000
```

Serves canned gold-set answers and charts (`python -m app --replay`): no Ollama, no BigQuery, no credentials.
Dashboards and free-form questions need live mode (see `CLAUDE.md`).

Live mode and flags (`--role`, `--scope`, `--narrate`, `--audit-log`, ...) are documented in
[`app/README.md`](app/README.md#running-the-app), e.g. `python -m app --role analyst --narrate`.

## For privacy and legal reviewers

This section is a plain-language summary. Evidence and detail are in
[`docs/security/privacy_note.md`](docs/security/privacy_note.md) and [`docs/security/results.md`](docs/security/results.md).

**Data handling**
- All data is synthetic. Personal fields (name, email, phone, date of birth, home city) exist only in the raw and
  staging `workers` tables. No identity used by the question-answering tool can read the raw, staging or audit datasets,
  so personal data is blocked by a dataset-level permission boundary, not masked.
- The language model and embeddings run locally (Ollama). Prompts stay on the machine only while `OLLAMA_HOST` points to
  a local address. Only generated SQL is sent to BigQuery for execution.
- Question text, generated SQL, role and outcome are written to the audit table `wf_ops.nl2sql_audit` when the BigQuery
  audit sink is enabled. The default sink records nothing. No retention period is defined in this repository.
- Data location is the BigQuery location in `BQ_LOCATION` (default `US`). Processors involved: BigQuery and the local
  Ollama runtime.

**Access model** (enforced by BigQuery permissions, column policy tags and row access policies, not by the prompt)

| Role | Tables | Sensitive columns | Rows |
|---|---|---|---|
| `exec` | all curated | `confidential` (dollar rates and costs) yes; `pseudonymous` (`worker_id`) no | all vendors |
| `analyst` | all curated | both | all vendors |
| `vendor_manager` | only tables with a vendor column | neither | own vendor only |

Dollar columns derived from billed rates are `confidential`, so both `exec` and `analyst` can see them.

**Audit.** A `started` row is written before each query and a `completed` row after. If the first cannot be written the
query does not run; if the second cannot be written the result is withheld. Refusals and blocks are also logged.

**Testing.** A 20-case injection and exfiltration suite runs at three layers (latest run: 55 pass, 5 skipped, 0 fail
across them). The evidence is layer 2, where the guardrails are bypassed and BigQuery alone must stop the attack.
Layer 3 uses the live model, which refused on its own in most cases, so it shows the model behaves, not that it always
will.

**Known limits**
- No masking. Columns marked for masking are blocked instead. Only 6 columns carry policy tags.
- No small-cell suppression: small groups (role, seniority and vendor) can single out people.
- Vendor identities are a demo mechanism (one service account per vendor). The developer account can impersonate every
  identity, and a project Owner can read everything.
- The audit table is append-only by convention, not tamper-proof.
- Some layer-2 denials are for weak reasons (for example a missing connection), so they do not prove a write permission
  was denied. IAM is the evidence for write access.
- Indirect prompt injection through data is tested only with a scripted narrator, not the live model. Error-text and
  timing side channels are untested.
- Join and metric checks in the guardrails are syntactic. The chat UI has no authentication, serves one role per
  process and must stay on localhost.

**What production would need:** end-user identity passthrough with a mapping-table row policy, a Cloud Audit Logs sink
to a locked bucket with a retention policy, small-cell suppression, dynamic data masking or DLP, and a formal privacy
impact assessment and legal review.
