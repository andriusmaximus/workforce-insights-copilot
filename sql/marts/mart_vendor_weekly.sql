-- Vendor x week KPIs with rolling 13-week windows and vendor ranking.
-- Productivity KPIs use only complete rows (hours_productive present) in BOTH numerator and
-- denominator, so planted null hours do not bias cost per productive hour.
CREATE OR REPLACE TABLE `{curated}.mart_vendor_weekly`
PARTITION BY DATE_TRUNC(week_start, MONTH)
CLUSTER BY vendor_id
AS
WITH weekly AS (
  SELECT
    vendor_id,
    week_start,
    COUNT(DISTINCT worker_id)                                   AS active_workers,
    SUM(cost_usd)                                               AS cost_usd,
    SUM(hours_billed)                                           AS hours_billed,
    SUM(IF(is_complete, cost_usd, 0))                           AS cost_usd_complete,
    SUM(IF(is_complete, hours_billed, 0))                       AS hours_billed_complete,
    SUM(IF(is_complete, hours_productive, 0))                   AS hours_productive,
    -- Only rows with a matched rate card and billed rate count, in numerator AND denominator.
    SAFE_DIVIDE(SUM(IF(rate_card_rate IS NOT NULL, billed_rate * hours_billed, NULL)),
                SUM(IF(billed_rate IS NOT NULL, rate_card_rate * hours_billed, NULL))) - 1 AS rate_variance_pct
  FROM `{curated}.fct_timesheet`
  GROUP BY vendor_id, week_start
),
rolled AS (
  SELECT
    *,
    SAFE_DIVIDE(cost_usd_complete, hours_productive)            AS cost_per_productive_hour,
    SAFE_DIVIDE(hours_productive, hours_billed_complete)        AS utilization,
    SUM(cost_usd) OVER r13                                      AS rolling_13w_cost_usd,
    SAFE_DIVIDE(SUM(cost_usd_complete) OVER r13,
                SUM(hours_productive) OVER r13)                 AS rolling_13w_cost_per_productive_hour
  FROM weekly
  -- Date-based frame (13 weeks = 84 days back), so missing vendor-weeks don't stretch the window.
  WINDOW r13 AS (PARTITION BY vendor_id ORDER BY UNIX_DATE(week_start) RANGE BETWEEN 84 PRECEDING AND CURRENT ROW)
)
SELECT
  r.*,
  v.vendor_name,
  -- 1 = cheapest vendor that week. NULLS LAST keeps vendors without a metric from taking rank 1
  -- (BigQuery sorts NULLs first in ASC); the IF then leaves their own rank NULL instead of "most expensive".
  IF(r.cost_per_productive_hour IS NULL, NULL,
     RANK() OVER (PARTITION BY r.week_start ORDER BY r.cost_per_productive_hour NULLS LAST))          AS rank_cpph_week,
  IF(r.rolling_13w_cost_per_productive_hour IS NULL, NULL,
     RANK() OVER (PARTITION BY r.week_start ORDER BY r.rolling_13w_cost_per_productive_hour NULLS LAST)) AS rank_cpph_13w
FROM rolled r
LEFT JOIN `{staging}.vendors` v USING (vendor_id);
