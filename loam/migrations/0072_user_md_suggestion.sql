-- Memory, Phase 4 (ADR 0032's amendment, loam.user_md): what a restricted agent suggests changing in USER.md, for
-- you to approve or dismiss on User & Memory. A nightly review compares Honcho's peer card of you with USER.md: an add that
-- fits goes in at once (`user_profile`), a patch or a remove waits here. `operations` are user_profile's, checked when it's
-- made against the version it was made against (`user_md_id`, NULL: none yet); `facts` are the card's it rests on.
-- Approve applies them to USER.md as it is then: a new version authored by the agent and its run, which names the
-- suggestion (`user_md.suggestion_id`); when they no longer apply, or the result no longer fits, it turns `stale`, `why`
-- saying so, and nothing is written. Dismissed ones stay, so the review doesn't suggest them again. No foreign keys, as
-- user_md: an agent's suggestions outlive it. AUTOINCREMENT: ids are never reused (docs/DESIGN.md).
CREATE TABLE user_md_suggestion (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    operations_json  TEXT NOT NULL,
    reason           TEXT NOT NULL,
    facts_json       TEXT NOT NULL,
    agent_id         INTEGER NOT NULL,
    run_id           INTEGER,
    user_md_id       INTEGER,
    state            TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'approved', 'dismissed', 'stale')),
    why              TEXT,                -- stale: why the operations no longer apply
    created_at       TEXT NOT NULL,
    decided_at       TEXT                 -- approved, dismissed or turned stale
);
CREATE INDEX user_md_suggestion_state ON user_md_suggestion (state, id);

-- The suggestion you approved that wrote this version; NULL for any other.
ALTER TABLE user_md ADD COLUMN suggestion_id INTEGER;
