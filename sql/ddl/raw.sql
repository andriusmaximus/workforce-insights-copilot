-- RAW layer: files exactly as delivered, plus lineage columns. Never cleaned here.
-- Facts are partitioned by the day they were loaded (_load_date) so a day can be
-- reloaded idempotently; dimensions are full snapshots (truncated on every run).

CREATE TABLE IF NOT EXISTS `{raw}.vendors` (
  vendor_id STRING, vendor_name STRING, vendor_type STRING, country STRING, contract_start DATE,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.cost_centers` (
  cost_center_id STRING, cost_center_name STRING, department STRING, region STRING,
  annual_budget_usd FLOAT64,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.rate_cards` (
  rate_card_id STRING, vendor_id STRING, role STRING, seniority STRING, hourly_rate FLOAT64,
  effective_from DATE, effective_to DATE,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.workers` (
  worker_id STRING, full_name STRING, email STRING, phone STRING, date_of_birth DATE,
  home_city STRING, vendor_id STRING, role STRING, seniority STRING, cost_center_id STRING,
  start_date DATE, end_date DATE, status STRING,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.engagements` (
  engagement_id STRING, worker_id STRING, vendor_id STRING, cost_center_id STRING,
  role STRING, seniority STRING, start_date DATE, end_date DATE,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.tasks` (
  task_id STRING, task_name STRING, department STRING, structured_input_pct FLOAT64,
  judgement_score INT64, systems_touched INT64,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{raw}.timesheets` (
  timesheet_id STRING, engagement_id STRING, worker_id STRING, vendor_id STRING,
  cost_center_id STRING, rate_card_id STRING, week_start DATE,
  hours_billed FLOAT64, hours_productive FLOAT64, billed_rate FLOAT64, cost_usd FLOAT64,
  ingested_at TIMESTAMP,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP)
PARTITION BY _load_date
CLUSTER BY vendor_id
OPTIONS (description = 'Raw weekly timesheets, one partition per ingestion day. Contains planted duplicates/nulls.');

CREATE TABLE IF NOT EXISTS `{raw}.task_logs` (
  log_id STRING, worker_id STRING, task_id STRING, log_date DATE, duration_minutes INT64,
  rework_flag BOOL, handoffs INT64,
  _load_date DATE, _source_file STRING, _loaded_at TIMESTAMP)
PARTITION BY _load_date
CLUSTER BY task_id
OPTIONS (description = 'Raw task logs, one partition per log day.');
