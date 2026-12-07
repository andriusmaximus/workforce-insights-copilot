-- Component 5 (ML for savings) output tables in the curated dataset. Written by `python -m ml.run` through a
-- throwaway `_build_<table>` and refreshed in place (DELETE + INSERT), so row policies, policy tags and
-- grants applied by semantic/enforce.py survive. Column order here is the order of the INSERT ... SELECT *.
-- These tables are latest-snapshot (no time column): the model re-scores everything each run.
-- The file is also the source of truth the semantic validator checks the ML entities against.

CREATE TABLE IF NOT EXISTS `{curated}.ml_task_clusters` (
  task_id STRING, task_name STRING, department STRING, cluster_id INT64, cluster_label STRING,
  automation_score FLOAT64, is_candidate BOOL, candidate_flag INT64, total_hours FLOAT64,
  as_of_week DATE, model_version STRING);

CREATE TABLE IF NOT EXISTS `{curated}.ml_role_automation` (
  worker_role STRING, seniority STRING, candidate_share FLOAT64, logged_hours FLOAT64,
  as_of_week DATE, model_version STRING);

CREATE TABLE IF NOT EXISTS `{curated}.ml_vendor_drift` (
  vendor_id STRING, as_of_week DATE, first_flag_week DATE, current_variance_pct FLOAT64,
  weeks_flagged INT64, severity STRING, drift_flag INT64, model_version STRING);

CREATE TABLE IF NOT EXISTS `{curated}.ml_spend_forecast` (
  vendor_id STRING, forecast_week DATE, forecast_hours FLOAT64, forecast_spend_usd FLOAT64,
  spend_lo_usd FLOAT64, spend_hi_usd FLOAT64, as_of_week DATE, model_version STRING);

CREATE TABLE IF NOT EXISTS `{curated}.ml_automation_savings` (
  worker_role STRING, seniority STRING, as_of_week DATE, candidate_share FLOAT64, billed_hours_13w FLOAT64,
  monthly_hours_saved_low FLOAT64, monthly_hours_saved_base FLOAT64, monthly_hours_saved_high FLOAT64,
  monthly_savings_usd_low FLOAT64, monthly_savings_usd_base FLOAT64, monthly_savings_usd_high FLOAT64,
  implementation_cost_usd FLOAT64, payback_months_base FLOAT64, assumptions_version INT64,
  model_version STRING);

CREATE TABLE IF NOT EXISTS `{curated}.ml_drift_recovery` (
  vendor_id STRING, as_of_week DATE, current_variance_pct FLOAT64, overbilled_usd_13w FLOAT64,
  overbilled_usd_annualized FLOAT64, projected_overbilled_usd_next_13w FLOAT64, model_version STRING);

-- Timesheet lines whose hours are far above that worker's own baseline. No worker_id on purpose.
CREATE TABLE IF NOT EXISTS `{curated}.ml_anomalies` (
  timesheet_id STRING, vendor_id STRING, week_start DATE, score FLOAT64, anomaly_flag INT64,
  as_of_week DATE, model_version STRING);
