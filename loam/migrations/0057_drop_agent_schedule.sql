-- The agents' Schedule goes: an agent runs for Run now, a chat turn or its inbox, which holds the recurring
-- tasks assigned to it. A schedule still set isn't converted: loam.db.migrate names each one in the log first. Past
-- runs keep trigger 'schedule', which agent_run's CHECK still allows, so the run log reads as it did.
ALTER TABLE agent DROP COLUMN schedule;
UPDATE agent_version SET snapshot_json = json_remove(snapshot_json, '$.schedule')
 WHERE json_type(snapshot_json, '$.schedule') IS NOT NULL;
