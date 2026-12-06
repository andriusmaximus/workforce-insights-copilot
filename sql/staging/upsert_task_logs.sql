BEGIN TRANSACTION;
DELETE FROM `{staging}.task_logs` WHERE log_id IN (SELECT log_id FROM `{staging}._batch_task_logs`);
INSERT INTO `{staging}.task_logs` SELECT * FROM `{staging}._batch_task_logs`;
COMMIT TRANSACTION;
