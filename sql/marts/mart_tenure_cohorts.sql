-- Retention curve by hire-quarter cohort. Only workers hired inside the observed window
-- (start_date >= first timesheet week) are used, to avoid left-censoring. A worker counts for
-- month n only once n months have elapsed since their start (right-censoring).
CREATE OR REPLACE TABLE `{curated}.mart_tenure_cohorts`
CLUSTER BY cohort_quarter
AS
WITH obs AS (
  SELECT MIN(week_start) AS first_week, MAX(DATE_ADD(week_start, INTERVAL 6 DAY)) AS as_of
  FROM `{staging}.timesheets`
),
cohort_workers AS (
  SELECT w.worker_id, DATE_TRUNC(w.start_date, QUARTER) AS cohort_quarter, w.start_date, w.end_date, obs.as_of
  FROM `{staging}.workers` w, obs
  WHERE w.start_date >= obs.first_week
),
grid AS (
  SELECT
    cw.cohort_quarter,
    n AS months_since_start,
    COUNTIF(DATE_ADD(cw.start_date, INTERVAL n MONTH) <= cw.as_of) AS observable_workers,
    COUNTIF(DATE_ADD(cw.start_date, INTERVAL n MONTH) <= cw.as_of
            AND (cw.end_date IS NULL OR cw.end_date >= DATE_ADD(cw.start_date, INTERVAL n MONTH))) AS retained_workers
  FROM cohort_workers cw, UNNEST(GENERATE_ARRAY(0, 23)) AS n
  GROUP BY cw.cohort_quarter, n
)
SELECT
  cohort_quarter,
  months_since_start,
  observable_workers,
  retained_workers,
  SAFE_DIVIDE(retained_workers, observable_workers) AS retention_rate,
  FIRST_VALUE(observable_workers) OVER w            AS cohort_size,
  SAFE_DIVIDE(retained_workers, observable_workers)
    - LAG(SAFE_DIVIDE(retained_workers, observable_workers)) OVER w AS retention_change_vs_prev_month
FROM grid
WHERE observable_workers > 0
WINDOW w AS (PARTITION BY cohort_quarter ORDER BY months_since_start);
