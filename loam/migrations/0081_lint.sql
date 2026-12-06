-- The vault lint (ADR 0019 "The vault lint"): a weekly pass over a vault's linted notes, its checks loam's, the
-- judgment the curator's, as the ingest's (migration 76).

-- A job: the one vault it lints, the one agent that runs it and how many problems a run gets. Yours alone (Settings →
-- Agents), so a task's text can't change what's read. One per vault: two would each be asked about every problem. A
-- vault deleted takes its job, and the job its ledger.
CREATE TABLE lint_job (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_id    INTEGER NOT NULL UNIQUE REFERENCES integration (id) ON DELETE CASCADE,
    agent_id    INTEGER NOT NULL REFERENCES agent (id),  -- only this agent reads its problems and reports on them
    cap         INTEGER NOT NULL DEFAULT 20 CHECK (cap BETWEEN 1 AND 100),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- The ledger, and so the job's cursor: one row per problem a run reported, by the blob of the note it is on. A problem
-- (`rule` and `key` on `path`) whose note's blob has a row of its job's is settled; an edit makes a new blob, and asks
-- again whatever is still wrong. `review` waits for you until you mark it `filed` or `dismissed`. `notes_json`: what
-- the run wrote for it, [{"vault_id", "path", "commit"}], each checked against the run's audit (note_log). `vault_id`
-- is the job's vault when the run reported. AUTOINCREMENT: an id is never handed out again.
CREATE TABLE lint (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       INTEGER NOT NULL REFERENCES lint_job (id) ON DELETE CASCADE,
    run_id       INTEGER NOT NULL,
    agent_id     INTEGER NOT NULL,
    vault_id     INTEGER NOT NULL,
    path         TEXT NOT NULL,
    sha          TEXT NOT NULL,
    rule         TEXT NOT NULL,
    key          TEXT NOT NULL DEFAULT '',  -- which one of the rule's on this note: a link's target, the other note's path
    outcome      TEXT NOT NULL CHECK (outcome IN ('fixed', 'skipped', 'review', 'filed', 'dismissed')),
    reason       TEXT,
    notes_json   TEXT NOT NULL DEFAULT '[]',
    at           TEXT NOT NULL,
    resolved_at  TEXT,                      -- when you filed or dismissed a review
    UNIQUE (job_id, run_id, vault_id, path, rule, key, sha)
);
