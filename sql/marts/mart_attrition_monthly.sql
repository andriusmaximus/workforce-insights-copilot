-- Vendor x month headcount, hires, terminations and attrition (monthly, rolling 3m, vs 6m ago).
-- Month range follows the loaded timesheets, so partial backfills stay consistent.
CREATE OR REPLACE TABLE `{curated}.mart_attrition_monthly`
CLUSTER BY vendor_id
AS
WITH bounds AS (
  SELECT DATE_TRUNC(MIN(week_start), MONTH) AS lo, DATE_TRUNC(MAX(week_start), MONTH) AS hi
  FROM `{staging}.timesheets`
),
months AS (
  SELECT m AS month_start, DATE_ADD(m, INTERVAL 1 MONTH) AS next_month
  FROM bounds, UNNEST(GENERATE_DATE_ARRAY(lo, hi, INTERVAL 1 MONTH)) AS m
),
monthly AS (
  SELECT
    w.vendor_id,
    mo.month_start,
    COUNTIF(w.start_date < mo.month_start
            AND (w.end_date IS NULL OR w.end_date >= mo.month_start))      AS headcount_start,
    COUNTIF(w.start_date >= mo.month_start AND w.start_date < mo.next_month) AS hires,
    COUNTIF(w.end_date  >= mo.month_start AND w.end_date  < mo.next_month)   AS terminations
  FROM months mo
  CROSS JOIN `{staging}.workers` w
  GROUP BY w.vendor_id, mo.month_start
),
rates AS (
  SELECT
    *,
    SAFE_DIVIDE(terminations, headcount_start)                              AS attrition_rate,
    SAFE_DIVIDE(SUM(terminations) OVER r3, SUM(headcount_start) OVER r3)    AS attrition_rate_3m
  FROM monthly
  WINDOW r3 AS (PARTITION BY vendor_id ORDER BY month_start ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
)
SELECT
  r.*,
  v.vendor_name,
  attrition_rate_3m - LAG(attrition_rate_3m, 6) OVER (PARTITION BY vendor_id ORDER BY month_start) AS attrition_rate_3m_change_vs_6m_ago,
  RANK() OVER (PARTITION BY month_start ORDER BY attrition_rate_3m DESC)                         AS rank_attrition_3m
FROM rates r
LEFT JOIN `{staging}.vendors` v USING (vendor_id);
