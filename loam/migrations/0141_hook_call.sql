-- Hand to an agent (ADR 0034's and ADR 0030's amendments; loam.hook_calls).
--
-- A hook's level (ADR 0066) is in its config, `level`, as a vault's is. A hook made before this has none, which would read
-- as `private` (levels.of_config) and make every change of its config look like a change of level: each is set to what a
-- new hook starts at, `restricted`. Only a hook set to Hand to an agent reads it, and none can be yet.
UPDATE integration SET config_json = json_set(config_json, '$.level', 'restricted')
WHERE kind = 'webhook' AND json_extract(config_json, '$.level') IS NULL;

-- A call to a hook set to Hand to an agent: waiting for you in your Inbox, or handed to the agent as a task. `content`
-- is the call as the agent gets it, as text (hook_calls.shown), and `content_hash` its SHA-256: an approval names it,
-- so what you allow is what the agent gets. `key`, the sender's (NULL without one); `changed`, 1 when it came while an
-- earlier call with that key and other content was waiting ("changed since"). Once handed: how (`once`, `days`,
-- `always`, or `allowance` for a call that went straight through on one), the task (`goal_id`), the agent, and its item
-- in the agent's inbox, by which the run that took it is found; its content is then the task's, so it's emptied here. A
-- dismissed call is deleted. AUTOINCREMENT: an id is never handed out again. It goes with its hook; the tasks stay yours.
CREATE TABLE hook_call (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    key             TEXT,
    content         TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    changed         INTEGER NOT NULL DEFAULT 0 CHECK (changed IN (0, 1)),
    created_at      TEXT NOT NULL,
    state           TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'handed')),
    how             TEXT CHECK (how IN ('once', 'days', 'always', 'allowance')),
    decided_at      TEXT,
    goal_id         TEXT,
    agent_id        INTEGER,
    inbox_item_id   INTEGER,
    CHECK ((state = 'waiting') = (how IS NULL AND decided_at IS NULL AND goal_id IS NULL))
);
CREATE INDEX hook_call_waiting ON hook_call (integration_id, state, key);
CREATE INDEX hook_call_handed ON hook_call (integration_id, decided_at) WHERE state = 'handed';

-- A standing allowance: the hook's calls go straight to its agent, without asking, until `until` (Allow for 30
-- days) or until you take it back (`until` NULL: Allow from now on). Given with a fresh code; Ask me first again, or a
-- change of the hook's action, agent, instruction or level, deletes it (webhook.Webhook.reconfigured).
CREATE TABLE hook_allowance (
    integration_id  INTEGER PRIMARY KEY REFERENCES integration (id) ON DELETE CASCADE,
    since           TEXT NOT NULL,
    until           TEXT
);
