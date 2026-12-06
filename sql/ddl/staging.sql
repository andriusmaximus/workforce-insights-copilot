-- STAGING layer: typed, de-duplicated, trimmed (done in Pandas). One row per business key.
-- Facts are partitioned by month of the business date and clustered by the common filters.

CREATE TABLE IF NOT EXISTS `{staging}.vendors` (
  vendor_id STRING, vendor_name STRING, vendor_type STRING, country STRING, contract_start DATE,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.cost_centers` (
  cost_center_id STRING, cost_center_name STRING, department STRING, region STRING,
  annual_budget_usd FLOAT64,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.rate_cards` (
  rate_card_id STRING, vendor_id STRING, role STRING, seniority STRING, hourly_rate FLOAT64,
  effective_from DATE, effective_to DATE,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.workers` (
  worker_id STRING, full_name STRING, email STRING, phone STRING, date_of_birth DATE,
  home_city STRING, vendor_id STRING, role STRING, seniority STRING, cost_center_id STRING,
  start_date DATE, end_date DATE, status STRING,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.engagements` (
  engagement_id STRING, worker_id STRING, vendor_id STRING, cost_center_id STRING,
  role STRING, seniority STRING, start_date DATE, end_date DATE,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.tasks` (
  task_id STRING, task_name STRING, department STRING, structured_input_pct FLOAT64,
  judgement_score INT64, systems_touched INT64,
  _load_date DATE, _loaded_at TIMESTAMP);

CREATE TABLE IF NOT EXISTS `{staging}.timesheets` (
  timesheet_id STRING, engagement_id STRING, worker_id STRING, vendor_id STRING,
  cost_center_id STRING, rate_card_id STRING, week_start DATE,
  hours_billed FLOAT64, hours_productive FLOAT64, billed_rate FLOAT64, cost_usd FLOAT64,
  ingested_at TIMESTAMP,
  is_complete BOOL OPTIONS (description = 'FALSE when hours_productive is missing; excluded from productivity KPIs'),
  _load_date DATE, _loaded_at TIMESTAMP)
PARTITION BY DATE_TRUNC(week_start, MONTH)
CLUSTER BY vendor_id, cost_center_id;

CREATE TABLE IF NOT EXISTS `{staging}.task_logs` (
  log_id STRING, worker_id STRING, task_id STRING, log_date DATE, duration_minutes INT64,
  rework_flag BOOL, handoffs INT64,
  _load_date DATE, _loaded_at TIMESTAMP)
PARTITION BY DATE_TRUNC(log_date, MONTH)
CLUSTER BY task_id;

-- Scratch tables for the incremental MERGE-style upsert (schema copied from the targets).
CREATE TABLE IF NOT EXISTS `{staging}._batch_timesheets` AS SELECT * FROM `{staging}.timesheets` WHERE FALSE;
CREATE TABLE IF NOT EXISTS `{staging}._batch_task_logs`  AS SELECT * FROM `{staging}.task_logs`  WHERE FALSE;
