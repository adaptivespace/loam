-- What a run created or changed: one row per thing per run, so a chat reply can link to it for good, whatever
-- happens to the thing afterwards. Written by loam.run_changes when an agent writes with its run token (NULL run: not
-- recorded). No foreign key, like the rest of the audit: runs are never deleted. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE run_change (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('goal', 'comment', 'event', 'contact')),
    ref         TEXT NOT NULL,                     -- its id: a goal's (a series' root), a comment's, an event's item, a contact's
    action      TEXT NOT NULL CHECK (action IN ('created', 'changed')),   -- the first thing the run did to it
    created_at  TEXT NOT NULL,
    UNIQUE (run_id, kind, ref)
);
