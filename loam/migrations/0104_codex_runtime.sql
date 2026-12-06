-- Codex CLI, a third runtime (ADR 0051): an agent's runtime may be 'codex'. SQLite can't change a CHECK, so agent
-- is rebuilt with every column, row, id and its sequence as they were (docs/DESIGN.md: ids are never reused), as 0052
-- did for reading_outbox. Foreign keys are off while this runs and checked before it commits (db.migrate): the tables
-- that point at agent name it, not its rowid, so they point at the new table once it has the name.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'agent'), 0) AS seq,
    EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'agent') AS had;  -- a row of 0 stays a row of 0
CREATE TABLE agent_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,    -- the principal id; never reused
    name          TEXT NOT NULL COLLATE NOCASE CHECK (lower(name) <> 'me'),
    description   TEXT NOT NULL DEFAULT '',
    soul_md       TEXT NOT NULL DEFAULT '',             -- its instructions: Claude-style Markdown with frontmatter
    runtime       TEXT NOT NULL DEFAULT 'claude-code' CHECK (runtime IN ('claude-code', 'codex', 'opencode')),
    model         TEXT NOT NULL DEFAULT '',             -- '' = the runtime's default
    can_read      INTEGER NOT NULL CHECK (can_read IN (0, 1)),
    can_write     INTEGER NOT NULL CHECK (can_write IN (0, 1)),
    can_calendar  INTEGER NOT NULL DEFAULT 0 CHECK (can_calendar IN (0, 1) AND (can_calendar = 0 OR can_write = 1)),
    state         TEXT NOT NULL DEFAULT 'enabled' CHECK (state IN ('enabled', 'paused')),  -- paused: its tokens get 403
    version       INTEGER NOT NULL DEFAULT 1,           -- the newest agent_version
    created_at    TEXT NOT NULL,
    modified_at   TEXT NOT NULL,
    deleted_at    TEXT,                                 -- a tombstone: only id and name still matter
    builtin_tools_json TEXT NOT NULL DEFAULT '[]',      -- 0016: built-in runtime tools it may use; everything else is denied
    run_requested_at   TEXT,                            -- 0016: Run now, pending until a run starts
    max_runs_per_day   INTEGER NOT NULL DEFAULT 20 CHECK (max_runs_per_day BETWEEN 1 AND 1000),
    can_contacts       INTEGER NOT NULL DEFAULT 0 CHECK (can_contacts IN (0, 1) AND (can_contacts = 0 OR can_read = 1)),
    can_assigned       INTEGER NOT NULL DEFAULT 0 CHECK (can_assigned IN (0, 1) AND NOT (can_assigned AND can_read)),
    grants_json        TEXT NOT NULL DEFAULT '[]',
    max_sends_per_hour INTEGER NOT NULL DEFAULT 10 CHECK (max_sends_per_hour BETWEEN 1 AND 1000),
    max_cost_usd       REAL NOT NULL DEFAULT 0 CHECK (max_cost_usd >= 0 AND max_cost_usd <= 1000),
    keep_transcripts   INTEGER NOT NULL DEFAULT 0 CHECK (keep_transcripts IN (0, 1)),
    can_reading        INTEGER NOT NULL DEFAULT 0 CHECK (can_reading IN (0, 1)),
    forget_memory      INTEGER NOT NULL DEFAULT 0,
    vault_grants_json  TEXT NOT NULL DEFAULT '[]',
    max_chats_per_day  INTEGER NOT NULL DEFAULT 100 CHECK (max_chats_per_day BETWEEN 1 AND 1000),
    skills_json        TEXT NOT NULL DEFAULT '[]',
    CHECK (can_read OR can_write)
);
INSERT INTO agent_new (id, name, description, soul_md, runtime, model, can_read, can_write, can_calendar, state, version, created_at,
                       modified_at, deleted_at, builtin_tools_json, run_requested_at, max_runs_per_day, can_contacts, can_assigned,
                       grants_json, max_sends_per_hour, max_cost_usd, keep_transcripts, can_reading, forget_memory, vault_grants_json,
                       max_chats_per_day, skills_json)
    SELECT id, name, description, soul_md, runtime, model, can_read, can_write, can_calendar, state, version, created_at,
           modified_at, deleted_at, builtin_tools_json, run_requested_at, max_runs_per_day, can_contacts, can_assigned,
           grants_json, max_sends_per_hour, max_cost_usd, keep_transcripts, can_reading, forget_memory, vault_grants_json,
           max_chats_per_day, skills_json FROM agent;
DROP TABLE agent;
ALTER TABLE agent_new RENAME TO agent;
CREATE UNIQUE INDEX agent_name ON agent (name) WHERE deleted_at IS NULL;  -- a deleted agent's name is free again
DELETE FROM sqlite_sequence WHERE name IN ('agent', 'agent_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'agent', max(seq, coalesce((SELECT max(id) FROM agent), 0)) FROM seed
    WHERE had OR max(seq, coalesce((SELECT max(id) FROM agent), 0)) > 0;
DROP TABLE seed;
