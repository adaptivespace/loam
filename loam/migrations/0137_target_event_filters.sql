-- Targets: one event each, and filters (loam.targets, ADR 0067's amendment). `briefing.sent` is gone. A
-- target made before keeps one event: `goal.done` if it took it, else `run.finished`. One that took only `briefing.sent`
-- has none (NULL, which no event matches): it's paused and needs attention until you choose one, with the code. Every
-- target starts with no filters. Deliveries already written stay as they are.
--
-- Columns are added and dropped, never the table rebuilt: a rebuild would cascade to webhook_delivery, and a parallel
-- branch's column would be lost in one of the two orders (loam.db).

ALTER TABLE webhook_target ADD COLUMN event TEXT CHECK (event IN ('goal.done', 'run.finished'));
-- What the event must match, per kind, each a list where any one matches; a kind left out matches all: goal.done's
-- {"tags": [tag keys], "assignees": [agent ids]}, run.finished's {"agents": [agent ids], "outcomes": [ok|failed|stopped]}.
ALTER TABLE webhook_target ADD COLUMN filters_json TEXT NOT NULL DEFAULT '{}';

UPDATE webhook_target SET event = CASE
    WHEN EXISTS (SELECT 1 FROM json_each(events_json) WHERE value = 'goal.done') THEN 'goal.done'
    WHEN EXISTS (SELECT 1 FROM json_each(events_json) WHERE value = 'run.finished') THEN 'run.finished' END;
UPDATE webhook_target SET enabled = 0, health = 'needs_attention', last_error = 'briefing.sent is gone: choose an event'
    WHERE event IS NULL;

ALTER TABLE webhook_target DROP COLUMN events_json;
