-- Runs (part 2): loam decides when an agent is due and hands out short-lived run tokens; n8n starts the run.
-- The schedule and the allowed built-in tools are part of the agent's definition, so they are versioned
-- (loam/agents.py VERSIONED); versions saved before this migration have neither and restore keeps today's value.
-- Run now is an action, not a version: a timestamp until the next run starts.

ALTER TABLE agent ADD COLUMN schedule TEXT NOT NULL DEFAULT '';               -- cron, 5 fields, server timezone; '' = only by hand
ALTER TABLE agent ADD COLUMN builtin_tools_json TEXT NOT NULL DEFAULT '[]';   -- built-in runtime tools it may use; everything else is denied
ALTER TABLE agent ADD COLUMN run_requested_at TEXT;                           -- Run now, pending until a run starts

-- One run of one agent, pinned to the version it started with. The run token is stored only as its sha256 and
-- cleared when the run ends; a run still 'running' after expires_at has expired (its token no longer works).
-- Kept when its agent is deleted: the log then shows "<name> (deleted)". No transcripts.
CREATE TABLE agent_run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,    -- never reused (docs/DESIGN.md)
    agent_id    INTEGER NOT NULL REFERENCES agent (id),
    version     INTEGER NOT NULL,
    trigger     TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual')),
    status      TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'ok', 'failed')),
    token_hash  TEXT UNIQUE,                          -- sha256 hex of the run token; NULL once the run has ended
    started_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    ended_at    TEXT,
    exit_code   INTEGER,
    cost_usd    REAL,
    summary     TEXT
);
CREATE INDEX agent_run_agent ON agent_run (agent_id, started_at);

-- The orchestrator's credential (n8n): it lists due runs, starts them and reports their end, nothing else.
-- Not an agent: it has no principal id and can't read or write anything in loam.
CREATE TABLE orchestrator_token (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused (docs/DESIGN.md)
    prefix        TEXT NOT NULL,                      -- 'loamorch_' + 4 chars: shown in the UI and logs instead of the token
    token_hash    TEXT NOT NULL UNIQUE,               -- sha256 hex of the whole token
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    last_used_ip  TEXT
);
