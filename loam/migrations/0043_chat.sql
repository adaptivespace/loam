-- Chat with agents (ADR 0020): conversations, their messages, and a turn as a run.
--
-- Runs gain the 'chat' trigger and the reply a chat run gives (its own field: the summary stays 2,000 characters).
-- SQLite can't change a CHECK, so agent_run is rebuilt, keeping its ids and its sequence (docs/DESIGN.md), as 0017 did.
-- Foreign keys are off while this runs and checked before it commits (db.migrate).
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'agent_run'), 0) AS seq;
CREATE TABLE agent_run_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,    -- never reused (docs/DESIGN.md)
    agent_id      INTEGER NOT NULL REFERENCES agent (id),
    version       INTEGER NOT NULL,
    trigger       TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'inbox', 'chat')),
    status        TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed')),
    token_hash    TEXT UNIQUE,                          -- sha256 hex of the run token; NULL once the run has ended
    started_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    ended_at      TEXT,
    exit_code     INTEGER,
    cost_usd      REAL,
    summary       TEXT,
    chain_depth   INTEGER NOT NULL DEFAULT 0,           -- the deepest new inbox item it started with
    inbox_cursor  INTEGER NOT NULL DEFAULT 0,           -- the agent's highest inbox item id when it started
    tools_json    TEXT,
    restricted    INTEGER NOT NULL DEFAULT 0
);
INSERT INTO agent_run_new (id, agent_id, version, trigger, status, token_hash, started_at, expires_at, ended_at, exit_code, cost_usd, summary,
                           chain_depth, inbox_cursor, tools_json, restricted)
    SELECT id, agent_id, version, trigger, status, token_hash, started_at, expires_at, ended_at, exit_code, cost_usd, summary,
           chain_depth, inbox_cursor, tools_json, restricted FROM agent_run;
DROP TABLE agent_run;
ALTER TABLE agent_run_new RENAME TO agent_run;
CREATE INDEX agent_run_agent ON agent_run (agent_id, started_at);
DELETE FROM sqlite_sequence WHERE name IN ('agent_run', 'agent_run_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'agent_run', max(seq, coalesce((SELECT max(id) FROM agent_run), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM agent_run), 0)) > 0;
DROP TABLE seed;

-- Chat turns have their own daily cap, versioned with the rest of the definition; scheduled runs keep max_runs_per_day.
ALTER TABLE agent ADD COLUMN max_chats_per_day INTEGER NOT NULL DEFAULT 100 CHECK (max_chats_per_day BETWEEN 1 AND 1000);

-- A conversation, kept until you delete it. ULID ids, never reused. `agent_id` is the agent it was started with;
-- `restricted` once any turn in it ran restricted, so a later run handed it is restricted too.
CREATE TABLE conversation (
    id          TEXT PRIMARY KEY,
    agent_id    INTEGER NOT NULL REFERENCES agent (id),
    title       TEXT NOT NULL,
    restricted  INTEGER NOT NULL DEFAULT 0 CHECK (restricted IN (0, 1)),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX conversation_updated ON conversation (updated_at);

-- A message: yours (author_id 0, state NULL) or an agent's reply, which is the turn: 'waiting' until a run takes it,
-- then 'starting' (the run exists), 'working' (its runner fetched the bundle), and 'done' with its text or 'failed'
-- with why. `run_id` has no foreign key, like the rest of the audit: runs are never deleted.
CREATE TABLE chat_message (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversation (id) ON DELETE CASCADE,
    author_id        INTEGER NOT NULL,
    text             TEXT NOT NULL DEFAULT '',
    run_id           INTEGER UNIQUE,
    state            TEXT CHECK (state IN ('waiting', 'starting', 'working', 'done', 'failed')),
    error            TEXT,
    created_at       TEXT NOT NULL,
    CHECK ((author_id = 0) = (state IS NULL))
);
CREATE INDEX chat_message_conversation ON chat_message (conversation_id, id);
CREATE INDEX chat_message_waiting ON chat_message (author_id, id) WHERE state = 'waiting';
