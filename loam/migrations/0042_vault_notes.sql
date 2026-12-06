-- Vaults' notes for agents (ADR 0019): a grant per agent and vault, read or write, versioned with the rest of the
-- agent's definition, as its channel grants are, but a list of its own ([{"vault_id", "level"}]): a vault is no gateway
-- account, has no ceiling but its integration's permission, and nothing of the channels' code walks it. A definition
-- saved before this has none. Columns added, no table rebuilt: every id and sequence stays as it is.
ALTER TABLE agent ADD COLUMN vault_grants_json TEXT NOT NULL DEFAULT '[]';

-- Each note an agent wrote, for the run audit beside its gateway actions and memory calls: which vault, which
-- path, what it did and the commit it made. The note's text is in git, never here. No foreign keys, like the rest of the
-- audit: runs are never deleted, and an agent's rows outlive it and its vault. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE note_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT NOT NULL,
    agent_id    INTEGER NOT NULL,
    run_id      INTEGER,                    -- the run it happened in (a run token); NULL: the agent's own token
    vault_id    INTEGER NOT NULL,           -- the vault's integration id
    path        TEXT NOT NULL,
    action      TEXT NOT NULL CHECK (action IN ('create', 'update', 'append')),
    commit_sha  TEXT NOT NULL
);
CREATE INDEX note_log_run ON note_log (run_id) WHERE run_id IS NOT NULL;
CREATE INDEX note_log_commit ON note_log (vault_id, commit_sha);
