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
