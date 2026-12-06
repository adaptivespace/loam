-- Targets: the fields you tick (loam.targets, ADR 0067's amendment). Each target keeps the list of its event's
-- fields it sends (each a name in the delivery's `data`; a nested one whole), never a JSON text of yours. Every target
-- made before keeps the four fields its event sent until now, so nothing it receives changes; one with no event yet
-- (it took only briefing.sent) has none, and gets the four of the event you choose for it.
--
-- A column added, never the table rebuilt: a rebuild would cascade to webhook_delivery (as 0137 says).

ALTER TABLE webhook_target ADD COLUMN fields_json TEXT NOT NULL DEFAULT '[]';

UPDATE webhook_target SET fields_json = CASE event
    WHEN 'goal.done' THEN '["goal_id", "title", "horizon", "done_date"]'
    WHEN 'run.finished' THEN '["run_id", "agent_id", "agent", "outcome"]'
    ELSE '[]' END;
