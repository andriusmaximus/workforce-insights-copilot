-- Cost centre x month spend vs budget, year-to-date running total and month-over-month change.
-- Weeks are assigned to the month of their Monday (week_start).
CREATE OR REPLACE TABLE `{curated}.mart_cost_center_monthly`
CLUSTER BY cost_center_id
AS
WITH monthly AS (
  SELECT
    cost_center_id,
    DATE_TRUNC(week_start, MONTH) AS month_start,
    SUM(cost_usd)                 AS cost_usd,
    SUM(hours_billed)             AS hours_billed
  FROM `{curated}.fct_timesheet`
  GROUP BY cost_center_id, month_start
)
SELECT
  m.cost_center_id,
  cc.cost_center_name,
  cc.department,
  cc.region,
  m.month_start,
  m.cost_usd,
  m.hours_billed,
  cc.annual_budget_usd / 12                                        AS monthly_budget_usd,
  SAFE_DIVIDE(m.cost_usd, cc.annual_budget_usd / 12)               AS budget_utilization,
  SUM(m.cost_usd) OVER (PARTITION BY m.cost_center_id, EXTRACT(YEAR FROM m.month_start)
                        ORDER BY m.month_start)                    AS ytd_cost_usd,
  SAFE_DIVIDE(m.cost_usd - LAG(m.cost_usd) OVER w, LAG(m.cost_usd) OVER w) AS mom_cost_change
FROM monthly m
LEFT JOIN `{staging}.cost_centers` cc USING (cost_center_id)
WINDOW w AS (PARTITION BY m.cost_center_id ORDER BY m.month_start);
