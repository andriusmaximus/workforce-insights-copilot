-- Fact: one row per worker-week, enriched with the contracted rate and worker tenure.
-- Partitioned by month of week_start, clustered by the most common filters.
CREATE OR REPLACE TABLE `{curated}.fct_timesheet`
PARTITION BY DATE_TRUNC(week_start, MONTH)
CLUSTER BY vendor_id, cost_center_id
AS
SELECT
  t.timesheet_id,
  t.engagement_id,
  t.worker_id,
  t.vendor_id,
  t.cost_center_id,
  t.rate_card_id,
  t.week_start,
  t.hours_billed,
  t.hours_productive,
  t.is_complete,
  t.billed_rate,
  rc.hourly_rate AS rate_card_rate,
  SAFE_DIVIDE(t.billed_rate, rc.hourly_rate) - 1 AS rate_variance_pct,
  t.cost_usd,
  DIV(DATE_DIFF(t.week_start, w.start_date, DAY), 7) AS tenure_weeks,
  w.role AS worker_role,
  w.seniority
FROM `{staging}.timesheets` t
LEFT JOIN `{staging}.rate_cards` rc USING (rate_card_id)
LEFT JOIN `{staging}.workers` w USING (worker_id);
