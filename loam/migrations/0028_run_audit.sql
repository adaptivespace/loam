-- Runs and audit: per run, the tools it called and its gateway actions; transcripts only for agents that keep them.
--
-- `keep_transcripts` is part of the definition (versioned), off for every agent: a transcript holds whatever the agent
-- read, private mail included. A run keeps one only when the version it's pinned to says so; loam purges it 30 days
-- after the run ended, as it keeps inbound messages, and at once when the agent is deleted.
ALTER TABLE agent ADD COLUMN keep_transcripts INTEGER NOT NULL DEFAULT 0 CHECK (keep_transcripts IN (0, 1));

-- [{"name", "calls", "errors"}]: the tools the runtime called, as the runner read them from its output (refusals count as
-- errors). NULL when nothing was reported: a run that ended before its agent started, or ended by n8n.
ALTER TABLE agent_run ADD COLUMN tools_json TEXT;

-- The run a send, hold or refusal happened in, when the agent acted with a run token (NULL: one of its own tokens, or
-- you). No foreign key, like the rest of the audit: runs are never deleted.
ALTER TABLE gateway_log ADD COLUMN run_id INTEGER;
CREATE INDEX gateway_log_run ON gateway_log (run_id) WHERE run_id IS NOT NULL;

-- A run's transcript: the runtime's JSON events, one per line, scrubbed of every secret loam handed out and cut at
-- runs.TRANSCRIPT_MAX characters. Keyed by its run, whose id is never reused (docs/DESIGN.md).
CREATE TABLE run_transcript (
    run_id      INTEGER NOT NULL REFERENCES agent_run (id),
    content     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (run_id)
) WITHOUT ROWID;
