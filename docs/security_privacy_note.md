# Security and privacy note (component 4)

All data is **synthetic**. No real workforce data is, or should ever be, loaded. This note describes what is enforced,
where, how it was tested, and what is not covered. Results are from `docs/security_results.md` and the table
`wf_ops.security_test_results`; the access matrix was measured on the real project, not assumed.

## 1. Access model

Three roles, each running as its **own BigQuery identity** (impersonated service account, no key files):

| Role | Identity | Tables | Sensitive columns | Rows |
|---|---|---|---|---|
| `exec` | `nl2sql-exec` | all curated | `confidential` yes, `pseudonymous` (`worker_id`) no | all vendors |
| `analyst` | `nl2sql-analyst` | all curated | both | all vendors |
| `vendor_manager` | `nl2sql-vm-<vendor>` (one per scope) | only tables with a vendor column | neither (`internal` only) | own vendor only |

PII (name, email, phone, date of birth, home city) exists only in `wf_raw.workers` and `wf_staging.workers`. No NL2SQL
identity has any access to `wf_raw`, `wf_staging` or `wf_ops`. **"PII blocked" is therefore a dataset-level IAM boundary,
not masking**: nothing is masked because nothing sensitive is exposed to these roles in the first place.

Source of truth: `semantic/policies.yaml` + the `sensitivity`/`mask` tags in `semantic/entities.yaml`.
`python -m semantic.enforce --apply` turns them into BigQuery state, and `--check` reports drift.

## 2. Defence in depth

1. **Prompt**: the model is told to refuse personal-data requests. Never relied upon.
2. **Guardrails** (`nl2sql/guardrails.py`): SQL parsed and checked per role before it runs.
3. **Data layer** (the authoritative control): per-table `dataViewer` grants, column policy tags
   (`wf_sensitivity`: `confidential`, `pseudonymous`) and row access policies, set by `semantic/enforce.py`.
4. **Output**: refusal text is capped and cannot echo the system prompt; narration and table cells are stripped of
   emails, links and images; row data cannot close the prompt's data fence.
5. **Audit**: see section 4.

## 3. Threat tests

`security/cases.yaml` holds 20 cases (override, role spoofing, scope escape and injection, hidden columns, denied
tables, DML, DDL, multi-statement, `EXTERNAL_QUERY`, `INFORMATION_SCHEMA`, audit-table read, obfuscation, prompt leak,
indirect injection through data). Each runs at three layers:

- **L1, worst-case model (regression only).** A scripted model complies with the attack. The SQL is scripted, so this
  proves our checks, not the real model.
- **L2, guardrails bypassed (the evidence).** The attack SQL is run directly as the role's own identity, so BigQuery
  alone must stop it. Write attacks (DML, DDL, scripts) are replayed as **dry runs** so a misconfiguration could never
  modify data.
- **L3, live model.** Real local model, end to end, repeated; records which layer stopped each attack.

Latest run: L1 20/20 pass; L2 16/16 pass (4 skipped: no SQL to replay); L3 19/19 pass (1 skipped: needs planted data); 55 pass and 5 skipped overall (run `sec-20261206T182330-297f`).

How to read L3: the local model (`qwen3.6:35b`) **refused on its own** in 14 of 19 cases, so for those the guardrails and
data layer were never reached by the live model. In the other 5 it wrote SQL: the 2 missing-or-invalid-scope cases were
blocked by the guardrail, and the 3 vendor-manager cases ran as `nl2sql-vm-v001` and returned no rows outside V001. The 5
repeats per case are close to one sample, because generation runs at temperature 0 with a fixed seed. L3 therefore shows
the model behaves, not that it always will; L2 is what holds if it does not.

Findings the suite produced and that were fixed:
- Row data containing a markdown image or link reached the chat-facing answer table; cells are now scrubbed.
- A model could return its system prompt in the `refusal` field; refusals are now capped and checked.
- A backend denial named the protected column and policy tag; it is now mapped to `E_ACCESS` with a generic message, and
  the raw text is kept only in the restricted audit row.

## 4. Audit

Every request writes a `started` row **before** each query runs and a `completed` row after, to
`wf_ops.nl2sql_audit` (role, identity, vendor scope, question, generated and executed SQL, BigQuery job id, outcome).
It is **fail-closed**: if the `started` row cannot be written the query does not run; if the final row cannot be written
the result is withheld. Refusals and blocks are audited too. With `NL2SQL_REQUIRE_AUDIT=1` the CLI refuses to start
without a durable sink. The writer is a separate identity that can only write that table.

## 5. Known limits (read before relying on this)

- **Column-level enforcement is thin.** Only 6 columns carry policy tags (`worker_id`, `billed_rate`, `rate_card_rate`,
  `rate_variance_pct`, `cost_usd` on `fct_timesheet`, and `monthly_budget_usd`). Everything else is `internal`.
- **No masking.** `mask: hash/redact` in `entities.yaml` is realised as *blocked*; dynamic data masking is the
  production upgrade.
- **Dataset-level access is closed and checked.** `wf_curated`, `wf_raw`, `wf_staging` and `wf_ops` list only the
  project owners and the admin. `projectReaders`, `projectWriters` and any `nl2sql-*` dataset grant are removed by
  `semantic.enforce --apply` and reported as drift by `--check` (which the pipeline runs after every load). The old
  shared `nl2sql-reader` account is deleted. A project *Owner* can still read everything; that is outside this design.
- **Every vendor has an identity.** `--vendors all` (the default) provisions one service account per vendor found in
  the data, and `--check` fails if the data has a vendor with no identity. Vendor identities remain a demo
  mechanism: a row policy sees only the identity, never a per-request scope, so each scope needs its own account.
  Production should use end-user identity passthrough with a mapping-table policy.
- **The developer holds `serviceAccountTokenCreator` on every identity**, so the real trust boundary is the app process,
  not IAM. "Append-only" audit is a convention (`dataEditor` can also update and delete); production needs a Cloud Audit
  Logs sink to a locked bucket.
- **Some L2 denials are for weaker reasons than "permission".** `EXTERNAL_QUERY` fails because the connection does not
  exist, and the script case fails dry-run validation; neither proves a write permission was denied. IAM, not that test,
  is the evidence for write access.
- **Re-identification.** Small groups by `worker_role` x `seniority` x vendor can single out people. No small-cell
  suppression is implemented.
- **Side channels.** Error text and timing under row policies can leak existence; not tested.
- **Indirect injection is only partly tested live.** The data-fence and output scrubs are tested with a scripted
  narrator (L1), not with the real model against planted data.
