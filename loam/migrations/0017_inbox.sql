-- The agent inbox and two run policies: an inbox trigger and a daily run cap.
--
-- An agent's inbox holds what it should react to: an @mention of it in a goal's title or notes or in a comment,
-- a reply on a thread it follows, and a goal assigned to it. Targets and authors are principal ids, never names
-- (docs/DESIGN.md), and both new tables are AUTOINCREMENT (docs/DESIGN.md): an item's id is also the inbox cursor.

-- Who has been mentioned where, so an edit that keeps a mention doesn't notify again. A thread is a goal's id, or
-- the series root for a recurring goal (a mention counts once for the series); `ref` is 'title', 'notes' or the
-- comment's id. Being mentioned in a thread makes an agent follow it.
CREATE TABLE mention (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER NOT NULL REFERENCES agent (id),
    thread_id   TEXT NOT NULL,
    ref         TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (agent_id, thread_id, ref)
);
CREATE INDEX mention_thread ON mention (thread_id);

CREATE TABLE inbox_item (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,   -- also the cursor: GET /inbox?since=<id>
    agent_id     INTEGER NOT NULL REFERENCES agent (id),
    kind         TEXT NOT NULL CHECK (kind IN ('mention', 'reply', 'assigned')),
    goal_id      TEXT NOT NULL,                      -- as the API addresses it: a goal or an occurrence id
    comment_id   TEXT,                               -- set when the item comes from a comment
    author_id    INTEGER NOT NULL,                   -- 0 you, > 0 an agent
    chain_depth  INTEGER NOT NULL CHECK (chain_depth >= 0),  -- 0 when you wrote it, else the writing run's depth + 1
    excerpt      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    done_at      TEXT                                -- POST /inbox/{id}/done
);
CREATE INDEX inbox_item_agent ON inbox_item (agent_id, id);

-- The daily cap: every run counts, whatever started it. Versioned with the rest of the definition.
ALTER TABLE agent ADD COLUMN max_runs_per_day INTEGER NOT NULL DEFAULT 20 CHECK (max_runs_per_day BETWEEN 1 AND 1000);

-- Runs gain the 'inbox' trigger, the chain depth their writes pass on, and the inbox cursor at their start (the
-- next run is due for items above it). SQLite can't change a CHECK, so agent_run is rebuilt, keeping its ids and
-- its sequence (docs/DESIGN.md). Foreign keys are off while this runs and checked before it commits (db.migrate).
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'agent_run'), 0) AS seq;
CREATE TABLE agent_run_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,    -- never reused (docs/DESIGN.md)
    agent_id      INTEGER NOT NULL REFERENCES agent (id),
    version       INTEGER NOT NULL,
    trigger       TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'inbox')),
    status        TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed')),
    token_hash    TEXT UNIQUE,                          -- sha256 hex of the run token; NULL once the run has ended
    started_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    ended_at      TEXT,
    exit_code     INTEGER,
    cost_usd      REAL,
    summary       TEXT,
    chain_depth   INTEGER NOT NULL DEFAULT 0,           -- the deepest new inbox item it started with
    inbox_cursor  INTEGER NOT NULL DEFAULT 0            -- the agent's highest inbox item id when it started
);
INSERT INTO agent_run_new (id, agent_id, version, trigger, status, token_hash, started_at, expires_at, ended_at, exit_code, cost_usd, summary)
    SELECT id, agent_id, version, trigger, status, token_hash, started_at, expires_at, ended_at, exit_code, cost_usd, summary FROM agent_run;
DROP TABLE agent_run;
ALTER TABLE agent_run_new RENAME TO agent_run;
CREATE INDEX agent_run_agent ON agent_run (agent_id, started_at);
DELETE FROM sqlite_sequence WHERE name IN ('agent_run', 'agent_run_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'agent_run', max(seq, coalesce((SELECT max(id) FROM agent_run), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM agent_run), 0)) > 0;
DROP TABLE seed;
