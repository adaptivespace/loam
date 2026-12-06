-- USER.md (ADR 0018's amendment, loam.user_md): who you are, in one short file every restricted agent carries in
-- its system prompt. One row per version, never changed or deleted: the newest is the file, and Undo writes an earlier
-- text again as a new one. `author_id` is you (0) or the agent that wrote it, with its run when it wrote in one. No
-- foreign keys, like memory: an agent's versions outlive it, under its tombstone's name. AUTOINCREMENT: ids are never
-- reused (docs/DESIGN.md).
CREATE TABLE user_md (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    body        TEXT NOT NULL,
    author_id   INTEGER NOT NULL,
    run_id      INTEGER,
    created_at  TEXT NOT NULL
);

-- The version a run's system prompt carries: the newest when it started, for a run of an agent restricted by its access
-- (agents.restricted); NULL for any other, or with no USER.md yet. A change during the run shows in the next one.
ALTER TABLE agent_run ADD COLUMN user_md_id INTEGER;
