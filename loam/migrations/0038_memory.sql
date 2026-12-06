-- Agent memory (ADR 0018): each remember and recall an agent makes, for the run audit beside its
-- gateway actions. What it remembered or asked is never kept here: that is in Honcho. No foreign keys, like the rest of
-- the audit: runs are never deleted, and an agent's rows outlive it. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE memory_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    agent_id  INTEGER NOT NULL,
    run_id    INTEGER,                                  -- the run it happened in (a run token); NULL: the agent's own token
    action    TEXT NOT NULL CHECK (action IN ('remember', 'recall')),
    outcome   TEXT NOT NULL CHECK (outcome IN ('ok', 'failed')),
    found     INTEGER                                   -- a recall's memories returned
);
CREATE INDEX memory_log_run ON memory_log (run_id) WHERE run_id IS NOT NULL;

-- A memory call that fails is in the Honcho integration's sync log: trigger 'agent', action 'memory'. SQLite can't
-- change a CHECK, so integration_log is rebuilt, keeping its ids and its sequence (docs/DESIGN.md), as migration 17 does.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'integration_log'), 0) AS seq;
CREATE TABLE integration_log_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    at              TEXT NOT NULL,
    trigger         TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'write', 'agent')),
    action          TEXT NOT NULL CHECK (action IN ('sync', 'write', 'discover', 'memory')),
    outcome         TEXT NOT NULL CHECK (outcome IN ('ok', 'warning', 'error', 'conflict')),
    counts_json     TEXT,                                    -- {added, updated, deleted, unchanged}
    message         TEXT,                                    -- scrubbed of secret values
    details_json    TEXT,                                    -- warnings, per-source results, a conflict's rejected fields
    acknowledged    INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
    principal_id    INTEGER                                  -- who caused a write (docs/DESIGN.md); shown as " by <name>"
);
INSERT INTO integration_log_new (id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id)
    SELECT id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id FROM integration_log;
DROP TABLE integration_log;
ALTER TABLE integration_log_new RENAME TO integration_log;
CREATE INDEX integration_log_at ON integration_log (integration_id, at);
DELETE FROM sqlite_sequence WHERE name IN ('integration_log', 'integration_log_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'integration_log', max(seq, coalesce((SELECT max(id) FROM integration_log), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM integration_log), 0)) > 0;
DROP TABLE seed;
