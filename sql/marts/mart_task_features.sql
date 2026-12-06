-- One row per task type with effort/repetitiveness features. Input for the clustering model
-- (component 5) and for "which roles could be automated" questions.
CREATE OR REPLACE TABLE `{curated}.mart_task_features`
AS
SELECT
  t.task_id,
  t.task_name,
  t.department,
  t.structured_input_pct,
  t.judgement_score,
  t.systems_touched,
  COUNT(l.log_id)                                                AS log_count,
  COUNT(DISTINCT l.worker_id)                                    AS distinct_workers,
  SUM(l.duration_minutes) / 60                                   AS total_hours,
  AVG(l.duration_minutes)                                        AS avg_duration_minutes,
  SAFE_DIVIDE(STDDEV_SAMP(l.duration_minutes), AVG(l.duration_minutes)) AS duration_cv,
  AVG(CAST(l.rework_flag AS INT64))                              AS rework_rate,
  AVG(l.handoffs)                                                AS avg_handoffs
FROM `{staging}.tasks` t
LEFT JOIN `{staging}.task_logs` l USING (task_id)
GROUP BY t.task_id, t.task_name, t.department, t.structured_input_pct, t.judgement_score, t.systems_touched;
