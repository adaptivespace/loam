-- Memory: `ask_memory` has a cap, 10 a run and outside a run 10 an hour, and an ask past it is refused
-- without asking Honcho, logged as refused; one made while memory is unavailable (no Honcho, or switched off) is logged
-- as unavailable, which the cap doesn't count and the run log shows as failed. SQLite can't change a CHECK, so memory_log
-- is rebuilt with both among its outcomes, keeping its ids and its sequence (docs/DESIGN.md), as migration 69 did; with an index
-- for the hour's count of the agent's own token's asks.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'memory_log'), 0) AS seq;
CREATE TABLE memory_log_new (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    agent_id  INTEGER NOT NULL,
    run_id    INTEGER,                                  -- the run it happened in (a run token); NULL: the agent's own token
    action    TEXT NOT NULL CHECK (action IN ('remember', 'recall', 'ask', 'search')),
    outcome   TEXT NOT NULL CHECK (outcome IN ('ok', 'failed', 'refused', 'unavailable')),
    found     INTEGER                                   -- a recall's memories returned
);
INSERT INTO memory_log_new (id, at, agent_id, run_id, action, outcome, found)
    SELECT id, at, agent_id, run_id, action, outcome, found FROM memory_log;
DROP TABLE memory_log;
ALTER TABLE memory_log_new RENAME TO memory_log;
CREATE INDEX memory_log_run ON memory_log (run_id) WHERE run_id IS NOT NULL;
CREATE INDEX memory_log_own ON memory_log (agent_id, at) WHERE run_id IS NULL;
DELETE FROM sqlite_sequence WHERE name IN ('memory_log', 'memory_log_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'memory_log', max(seq, coalesce((SELECT max(id) FROM memory_log), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM memory_log), 0)) > 0;
DROP TABLE seed;
