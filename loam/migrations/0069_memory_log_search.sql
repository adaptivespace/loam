-- Memory, Phase 3: an agent searches what happened (`search_episodes`, Honcho's message search), audited
-- beside its other memory calls. SQLite can't change a CHECK, so memory_log is rebuilt with `search` among its actions, keeping its
-- ids and its sequence (docs/DESIGN.md), as migration 68 did.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'memory_log'), 0) AS seq;
CREATE TABLE memory_log_new (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    agent_id  INTEGER NOT NULL,
    run_id    INTEGER,                                  -- the run it happened in (a run token); NULL: the agent's own token
    action    TEXT NOT NULL CHECK (action IN ('remember', 'recall', 'ask', 'search')),
    outcome   TEXT NOT NULL CHECK (outcome IN ('ok', 'failed')),
    found     INTEGER                                   -- a recall's memories returned
);
INSERT INTO memory_log_new (id, at, agent_id, run_id, action, outcome, found)
    SELECT id, at, agent_id, run_id, action, outcome, found FROM memory_log;
DROP TABLE memory_log;
ALTER TABLE memory_log_new RENAME TO memory_log;
CREATE INDEX memory_log_run ON memory_log (run_id) WHERE run_id IS NOT NULL;
DELETE FROM sqlite_sequence WHERE name IN ('memory_log', 'memory_log_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'memory_log', max(seq, coalesce((SELECT max(id) FROM memory_log), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM memory_log), 0)) > 0;
DROP TABLE seed;
