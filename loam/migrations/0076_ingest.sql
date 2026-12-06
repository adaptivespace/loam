-- The ingest (ADR 0019 "The ingest"): the deterministic half of the curator's job.

-- A job: the one agent that runs it, which notes of which vaults are its sources (glob patterns, `**` any folders), the
-- vault each source vault's notes are filed in (a vault without a tag, Meetings, files each by its own tags first), how
-- many sources a run gets, and from which day. Yours alone (Settings → Agents), so a task's text can't change what's
-- read. `sources_json`: [{"vault_id", "patterns": [...], "target_vault_id"}].
CREATE TABLE ingest_job (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL UNIQUE,
    agent_id      INTEGER NOT NULL REFERENCES agent (id),  -- only this agent reads its sources and reports on them
    sources_json  TEXT NOT NULL,
    cap           INTEGER NOT NULL DEFAULT 10 CHECK (cap BETWEEN 1 AND 50),
    since         TEXT,                          -- YYYY-MM-DD: a note last changed before it is never a source
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- The ledger, and so the job's cursor: one row per source a run reported, by the blob it read. A source whose blob
-- has a row of its job's is done; an edit makes a new blob, and a source again. `review` waits for you ("Needs you" on
-- the Knowledge page's Changes view) until you mark it `filed` or `dismissed`. `notes_json`: what the run wrote for it,
-- [{"vault_id", "path", "commit"}], each checked against the run's audit (note_log). A deleted job takes its ledger
-- with it. AUTOINCREMENT: an id is never handed out again.
CREATE TABLE ingest (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       INTEGER NOT NULL REFERENCES ingest_job (id) ON DELETE CASCADE,
    run_id       INTEGER NOT NULL,
    agent_id     INTEGER NOT NULL,
    vault_id     INTEGER NOT NULL,
    path         TEXT NOT NULL,
    sha          TEXT NOT NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('filed', 'skipped', 'review', 'dismissed')),
    reason       TEXT,
    notes_json   TEXT NOT NULL DEFAULT '[]',
    at           TEXT NOT NULL,
    resolved_at  TEXT,                           -- when you filed or dismissed a review
    UNIQUE (job_id, run_id, vault_id, path, sha)  -- its index serves a job's lookups too
);
