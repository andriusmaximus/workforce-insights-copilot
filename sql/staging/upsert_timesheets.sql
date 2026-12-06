-- Atomic, idempotent upsert of the cleaned batch into staging.timesheets (key: timesheet_id).
-- Re-running a day (or a late-arriving correction) replaces the rows instead of duplicating them.
BEGIN TRANSACTION;
DELETE FROM `{staging}.timesheets` WHERE timesheet_id IN (SELECT timesheet_id FROM `{staging}._batch_timesheets`);
INSERT INTO `{staging}.timesheets` SELECT * FROM `{staging}._batch_timesheets`;
COMMIT TRANSACTION;
