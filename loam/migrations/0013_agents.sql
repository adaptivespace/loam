-- Agents: an agent is who acts, a token is only a credential issued for one. The scopes move from the
-- token to its agent, so changing the agent changes what all of its tokens may do, on their next request.
-- Each existing token becomes an agent with the same name and scopes and an empty soul (version 1), and keeps
-- its id, hash and last use. Nothing an agent calls changes.
--
-- Authorship is stored as a principal id, not a name: 0 is you (`me`), anything else an agent's id. So an agent
-- can be renamed (everything it wrote shows the new name) and deleted (its row stays as a tombstone, id and last
-- name, and its work shows "<name> (deleted)"). Ids are never reused, so a new agent with an old name starts
-- with nothing. Names written by tokens revoked before agents existed become tombstones too.

CREATE TABLE agent (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,    -- the principal id; never reused
    name          TEXT NOT NULL COLLATE NOCASE CHECK (lower(name) <> 'me'),
    description   TEXT NOT NULL DEFAULT '',
    soul_md       TEXT NOT NULL DEFAULT '',             -- its instructions: Claude-style Markdown with frontmatter
    runtime       TEXT NOT NULL DEFAULT 'claude-code' CHECK (runtime IN ('claude-code', 'opencode')),
    model         TEXT NOT NULL DEFAULT '',             -- '' = the runtime's default
    can_read      INTEGER NOT NULL CHECK (can_read IN (0, 1)),
    can_write     INTEGER NOT NULL CHECK (can_write IN (0, 1)),
    can_calendar  INTEGER NOT NULL DEFAULT 0 CHECK (can_calendar IN (0, 1) AND (can_calendar = 0 OR can_write = 1)),
    state         TEXT NOT NULL DEFAULT 'enabled' CHECK (state IN ('enabled', 'paused')),  -- paused: its tokens get 403
    version       INTEGER NOT NULL DEFAULT 1,           -- the newest agent_version
    created_at    TEXT NOT NULL,
    modified_at   TEXT NOT NULL,
    deleted_at    TEXT,                                 -- a tombstone: only id and name still matter
    CHECK (can_read OR can_write)
);
CREATE UNIQUE INDEX agent_name ON agent (name) WHERE deleted_at IS NULL;  -- a deleted agent's name is free again

-- Every change to what an agent is, as a full snapshot of loam/agents.py VERSIONED. Deleted with the agent.
CREATE TABLE agent_version (
    agent_id      INTEGER NOT NULL REFERENCES agent (id),
    version       INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    restored_from INTEGER,                              -- set when this version is a restore of an older one
    created_at    TEXT NOT NULL,
    PRIMARY KEY (agent_id, version)
);

CREATE TABLE api_token (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,    -- never reused (docs/DESIGN.md)
    agent_id      INTEGER NOT NULL REFERENCES agent (id),
    prefix        TEXT NOT NULL,                        -- 'loam_<slug>_' + 4 chars: shown in the UI and logs instead of the token
    token_hash    TEXT NOT NULL UNIQUE,                 -- sha256 hex of the whole token
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    last_used_ip  TEXT
);
CREATE INDEX api_token_agent ON api_token (agent_id);

INSERT INTO agent (name, can_read, can_write, can_calendar, created_at, modified_at)
    SELECT name, can_read, can_write, can_calendar, created_at, created_at FROM api_client ORDER BY id;
INSERT INTO agent_version (agent_id, version, snapshot_json, created_at)
    SELECT id, 1, json_object('name', name, 'description', description, 'soul_md', soul_md, 'runtime', runtime, 'model', model,
                              'can_read', can_read, 'can_write', can_write, 'can_calendar', can_calendar), created_at
    FROM agent;
INSERT INTO api_token (id, agent_id, prefix, token_hash, created_at, last_used_at, last_used_ip)
    SELECT c.id, a.id, c.prefix, c.token_hash, c.created_at, c.last_used_at, c.last_used_ip
    FROM api_client c JOIN agent a ON a.name = c.name;
DROP TABLE api_client;

-- Authors with no agent (their token was revoked): tombstones, so their work keeps its name. Syncs wrote as
-- "integration:<name>"; they map to minus the integration's id (agents.integration_principal).
INSERT INTO agent (name, can_read, can_write, created_at, modified_at, deleted_at)
    SELECT name, 1, 0, now, now, now FROM (
        SELECT n AS name, strftime('%Y-%m-%dT%H:%M:%fZ', 'now') AS now FROM (
            SELECT created_by AS n FROM goal UNION SELECT modified_by FROM goal UNION SELECT modified_by FROM goal_occurrence
            UNION SELECT author FROM comment UNION SELECT created_by FROM item_goal_link)
        WHERE lower(n) <> 'me' AND n NOT LIKE 'integration:%' AND n COLLATE NOCASE NOT IN (SELECT name FROM agent)
        GROUP BY n COLLATE NOCASE);

-- Every stored name → its principal id: 0 is you, agents by name (case-insensitive, as token names were), and
-- integrations by name. One deleted before now gets an id above every integration id in use, shown "integration
-- (deleted)"; migration 14 makes integration ids AUTOINCREMENT from above these, so none comes back.
CREATE TEMP TABLE principal_map (name TEXT PRIMARY KEY COLLATE NOCASE, id INTEGER NOT NULL);
INSERT INTO principal_map VALUES ('me', 0);
INSERT INTO principal_map SELECT name, id FROM agent;
INSERT OR IGNORE INTO principal_map SELECT 'integration:' || name, -min(id) FROM integration GROUP BY name;
INSERT OR IGNORE INTO principal_map
    SELECT n, -(top + row_number() OVER (ORDER BY n)) FROM (
        SELECT DISTINCT n FROM (SELECT created_by AS n FROM goal UNION SELECT modified_by FROM goal
                                UNION SELECT modified_by FROM goal_occurrence)
        WHERE n LIKE 'integration:%' AND n COLLATE NOCASE NOT IN (SELECT name FROM principal_map)),
    (SELECT max(coalesce((SELECT max(id) FROM integration), 0), coalesce((SELECT max(integration_id) FROM integration_log), 0),
                coalesce((SELECT max(integration_id) FROM integration_source), 0)) AS top);

-- Names → ids. A name with no id fails the NOT NULL, so a migration that missed one stops instead of guessing.
ALTER TABLE goal ADD COLUMN created_by_id INTEGER NOT NULL DEFAULT 0;
ALTER TABLE goal ADD COLUMN modified_by_id INTEGER NOT NULL DEFAULT 0;
UPDATE goal SET created_by_id = (SELECT id FROM principal_map WHERE name = goal.created_by),
                modified_by_id = (SELECT id FROM principal_map WHERE name = goal.modified_by);
ALTER TABLE goal DROP COLUMN created_by;
ALTER TABLE goal DROP COLUMN modified_by;

ALTER TABLE goal_occurrence ADD COLUMN modified_by_id INTEGER NOT NULL DEFAULT 0;
UPDATE goal_occurrence SET modified_by_id = (SELECT id FROM principal_map WHERE name = goal_occurrence.modified_by);
ALTER TABLE goal_occurrence DROP COLUMN modified_by;

ALTER TABLE comment ADD COLUMN author_id INTEGER NOT NULL DEFAULT 0;
UPDATE comment SET author_id = (SELECT id FROM principal_map WHERE name = comment.author);
ALTER TABLE comment DROP COLUMN author;

ALTER TABLE item_goal_link ADD COLUMN created_by_id INTEGER NOT NULL DEFAULT 0;
UPDATE item_goal_link SET created_by_id = (SELECT id FROM principal_map WHERE name = item_goal_link.created_by);
ALTER TABLE item_goal_link DROP COLUMN created_by;

-- Calendar writes logged "<calendar>: <action> by <name>": the name moves to principal_id, resolved when shown.
ALTER TABLE integration_log ADD COLUMN principal_id INTEGER;
UPDATE integration_log SET
    principal_id = p.id, message = substr(message, 1, length(message) - length(' by ' || p.name))
    FROM principal_map AS p
    WHERE integration_log.action = 'write' AND integration_log.outcome = 'ok'
      AND substr(integration_log.message, -length(' by ' || p.name)) = ' by ' || p.name;

DROP TABLE principal_map;
