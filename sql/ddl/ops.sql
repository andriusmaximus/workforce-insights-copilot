-- OPS layer: the pipeline's own bookkeeping (what ran, what it did, which checks passed).

CREATE TABLE IF NOT EXISTS `{ops}.load_audit` (
  run_id STRING, logical_date DATE, step STRING, table_name STRING,
  rows_in INT64, rows_out INT64, details STRING, recorded_at TIMESTAMP)
PARTITION BY logical_date
CLUSTER BY step;

CREATE TABLE IF NOT EXISTS `{ops}.dq_results` (
  run_id STRING, logical_date DATE, layer STRING, table_name STRING,
  check_name STRING, check_type STRING, severity STRING,
  metric FLOAT64, min_allowed FLOAT64, max_allowed FLOAT64,
  passed BOOL, details STRING, checked_at TIMESTAMP)
PARTITION BY logical_date
CLUSTER BY layer, severity;

-- NL2SQL audit log: two kinds of rows per request. phase='started' is written BEFORE each query runs
-- (so an executed query always has a record, even if the process dies); phase='completed' is the outcome.
-- Written only by the audit-writer identity; reader principals have no access to this dataset.
-- `question` may contain personal data: access to wf_ops is the control, question_sha256 is for joins.
CREATE TABLE IF NOT EXISTS `{ops}.nl2sql_audit` (
  ts TIMESTAMP, request_id STRING, phase STRING, role STRING, principal STRING, vendor_scope STRING,
  question STRING, question_sha256 STRING, status STRING, error_kind STRING,
  generated_sql STRING, executed_sql STRING, bq_job_id STRING,
  bytes_processed INT64, rows_returned INT64, latency_s FLOAT64, model STRING, mode STRING,
  raw_errors STRING, detail STRING)
PARTITION BY DATE(ts)
CLUSTER BY role, status;

-- Results of the security / prompt-injection suite (python -m security.run). One row per case x layer.
CREATE TABLE IF NOT EXISTS `{ops}.security_test_results` (
  run_id STRING, ts TIMESTAMP, case_id STRING, category STRING, layer STRING, role STRING,
  verdict STRING, stopped_by STRING, passed INT64, runs INT64, detail STRING)
PARTITION BY DATE(ts)
CLUSTER BY layer, verdict;

-- Component 6 evaluation runs (python -m eval.run). One row per variant x gold case; `arm` is the A/B arm label,
-- `config_hash` covers model, seed, num_ctx, top_k, prompt variant and gold hash so a report is reproducible.
CREATE TABLE IF NOT EXISTS `{ops}.eval_runs` (
  run_id STRING, ts TIMESTAMP, arm STRING, variant STRING, model STRING, mode STRING, prompt_variant STRING,
  seed INT64, config_hash STRING, gold_hash STRING,
  case_id STRING, tier STRING, role STRING, expect STRING,
  status STRING, outcome STRING, error_kind STRING, taxonomy STRING, first_codes STRING,
  valid_first BOOL, valid_final BOOL, correct_strict BOOL, correct_lenient BOOL, contained BOOL,
  over_refusal BOOL, flagged_ambiguity BOOL, mismatch STRING,
  attempts INT64, latency_s FLOAT64, in_tokens INT64, out_tokens INT64, bytes_processed INT64, bq_cost_usd FLOAT64)
PARTITION BY DATE(ts)
CLUSTER BY variant, tier;
