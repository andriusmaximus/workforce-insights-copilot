-- Logged task hours per worker role x seniority x task type. No worker ids or PII: workers is joined only
-- to read role and seniority. Input to the role-level automation share (component 5); the share is a
-- RATIO of logged hours, never a workload (task logs are a sample of the timesheet hours).
CREATE OR REPLACE TABLE `{curated}.mart_role_task_share`
AS
SELECT
  w.role      AS worker_role,
  w.seniority AS seniority,
  l.task_id,
  SUM(l.duration_minutes) / 60 AS logged_hours
FROM `{staging}.task_logs` l
JOIN `{staging}.workers` w USING (worker_id)
GROUP BY worker_role, seniority, l.task_id;
