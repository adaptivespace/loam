-- Agent mentions in calendar events. Event text often comes from other people, so `@assistant` in an event counts
-- only where loam knows who wrote it: a write through loam counts as its writer's, and a sync only in a calendar you
-- marked as one only you write to, for events that aren't invites and that no agent last wrote through loam.

-- A calendar only you write to (off by default; changed from your browser session only): what a sync brings in
-- from it counts as written by you.
ALTER TABLE integration_source ADD COLUMN owner_only INTEGER NOT NULL DEFAULT 0 CHECK (owner_only IN (0, 1));

-- Who last wrote an event through loam, by its calendar and UID (a series' UID too, should it become one later). Kept
-- after a delete, so a create that names its own id can't take a UID someone else last wrote (docs/DESIGN.md). The UID alone
-- proves nothing: anyone can send an invite whose UID ends in loam's own @domain.
CREATE TABLE event_writer (
    source_id   INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    uid         TEXT NOT NULL,
    writer_id   INTEGER NOT NULL,                    -- 0 you, > 0 an agent
    written_at  TEXT NOT NULL,
    PRIMARY KEY (source_id, uid)
) WITHOUT ROWID;

-- Inbox items may now come from an event: `mention` with event_id (the item's id, as GET /events answers it) and no
-- goal. SQLite can't drop a NOT NULL, so inbox_item is rebuilt, keeping its ids and its sequence: an item's id is
-- the inbox cursor (docs/DESIGN.md). Foreign keys are off while this runs and checked before it commits (db.migrate).
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'inbox_item'), 0) AS seq;
CREATE TABLE inbox_item_new (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,   -- also the cursor: GET /inbox?since=<id>
    agent_id     INTEGER NOT NULL REFERENCES agent (id),
    kind         TEXT NOT NULL CHECK (kind IN ('mention', 'reply', 'assigned')),
    goal_id      TEXT,                               -- as the API addresses it: a goal or an occurrence id
    comment_id   TEXT,                               -- set when the item comes from a comment
    event_id     INTEGER,                            -- set when it comes from a calendar event; no FK: syncs delete items
    author_id    INTEGER NOT NULL,                   -- 0 you, > 0 an agent
    chain_depth  INTEGER NOT NULL CHECK (chain_depth >= 0),  -- 0 when you wrote it, else the writing run's depth + 1
    excerpt      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    done_at      TEXT,                               -- POST /inbox/{id}/done
    CHECK ((goal_id IS NULL) <> (event_id IS NULL) AND (event_id IS NULL OR (kind = 'mention' AND comment_id IS NULL)))
);
INSERT INTO inbox_item_new (id, agent_id, kind, goal_id, comment_id, author_id, chain_depth, excerpt, created_at, done_at)
    SELECT id, agent_id, kind, goal_id, comment_id, author_id, chain_depth, excerpt, created_at, done_at FROM inbox_item;
DROP TABLE inbox_item;
ALTER TABLE inbox_item_new RENAME TO inbox_item;
CREATE INDEX inbox_item_agent ON inbox_item (agent_id, id);
DELETE FROM sqlite_sequence WHERE name IN ('inbox_item', 'inbox_item_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'inbox_item', max(seq, coalesce((SELECT max(id) FROM inbox_item), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM inbox_item), 0)) > 0;
DROP TABLE seed;
