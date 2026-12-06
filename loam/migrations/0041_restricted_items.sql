-- Restricted inbox items and comments (ADR 0018): what a restricted agent or run writes into an inbox, and its
-- comments, are marked as its memories are, so the run they're handed to is restricted until it ends, however
-- either agent is narrowed later. A pick-up keeps its assigner's mark until it's handed out as an item. Columns added,
-- no table rebuilt: every id and sequence stays as it is.
ALTER TABLE inbox_item ADD COLUMN restricted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE comment ADD COLUMN restricted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pickup ADD COLUMN restricted INTEGER NOT NULL DEFAULT 0;

-- Fail closed: what was written before this migration has no mark, so the items (done ones too: a run starts
-- restricted while a done mention or assignment leads to a goal in its reach), pick-ups and comments of every agent
-- restricted now count as restricted. Restricted as agents.restricted says: a private source in its scopes, a grant on
-- a private account it may read (any level reads; nothing on another agent's own account), or its run in progress that
-- has seen private data. A deleted agent counts by its last definition, as there.
CREATE TEMP TABLE held AS SELECT a.id FROM agent a WHERE a.can_read = 1 OR a.can_contacts = 1 OR a.can_reading = 1
    OR EXISTS (SELECT 1 FROM json_each(a.grants_json) g JOIN account c ON c.integration_id = json_extract(g.value, '$.account_id')
               WHERE c.sensitivity = 'private' AND (c.type <> 'agent' OR c.agent_id = a.id))
    OR EXISTS (SELECT 1 FROM agent_run r WHERE r.agent_id = a.id AND r.status = 'running' AND r.restricted = 1);
-- And whatever an agent wrote during one of its restricted runs (from its start to its end, or its expiry), however it
-- was narrowed since. Timestamps are all UTC ISO with milliseconds, so they compare as text. An item handed out from a
-- pick-up has created_at = max(its time, when it was assigned), so the window can miss it; its pick-up row is caught.
CREATE TEMP TABLE spell AS SELECT agent_id, started_at AS since, coalesce(ended_at, expires_at) AS until FROM agent_run WHERE restricted = 1;
UPDATE inbox_item SET restricted = 1 WHERE author_id IN (SELECT id FROM held)
    OR EXISTS (SELECT 1 FROM spell s WHERE s.agent_id = inbox_item.author_id AND inbox_item.created_at BETWEEN s.since AND s.until);
UPDATE pickup SET restricted = 1 WHERE author_id IN (SELECT id FROM held)
    OR EXISTS (SELECT 1 FROM spell s WHERE s.agent_id = pickup.author_id AND pickup.created_at BETWEEN s.since AND s.until);
UPDATE comment SET restricted = 1 WHERE author_id IN (SELECT id FROM held)
    OR EXISTS (SELECT 1 FROM spell s WHERE s.agent_id = comment.author_id AND comment.created_at BETWEEN s.since AND s.until);
DROP TABLE held;
DROP TABLE spell;

-- A run in progress may have been handed one of them already: restricted until it ends, as migration 39 did.
UPDATE agent_run SET restricted = 1 WHERE status = 'running';
