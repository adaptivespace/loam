-- The channel gateway's inbound side (ADR 0009, loam.inbound). A channel's messages are items
-- (item_type 'message', core.Inbound) synced like any delta kind; what's new is who they're from and whom they wake.

-- Provenance, set by the gateway core when a message is stored, from what its connector proved (core.Sender)
-- and your own addresses: never by an adapter or an agent. NULL on everything that isn't a message.
ALTER TABLE item ADD COLUMN provenance TEXT CHECK (provenance IN ('owner', 'known', 'unknown'));

-- A message from you that mentions an agent, or reaches its own account, becomes an inbox item: `mention`
-- or `message`, with message_id (the item's id, as GET /messages answers it; no FK: messages are purged after 30
-- days, and the item says so then). SQLite can't change a CHECK, so inbox_item is rebuilt, keeping its ids and its
-- sequence: an item's id is the inbox cursor (docs/DESIGN.md). Foreign keys are off while this runs and checked before it
-- commits (db.migrate).
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'inbox_item'), 0) AS seq;
CREATE TABLE inbox_item_new (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,   -- also the cursor: GET /inbox?since=<id>
    agent_id     INTEGER NOT NULL REFERENCES agent (id),
    kind         TEXT NOT NULL CHECK (kind IN ('mention', 'reply', 'assigned', 'message')),
    goal_id      TEXT,                               -- as the API addresses it: a goal or an occurrence id
    comment_id   TEXT,                               -- set when the item comes from a comment
    event_id     INTEGER,                            -- set when it comes from a calendar event; no FK: syncs delete items
    message_id   INTEGER,                            -- set when it comes from a channel's message; no FK: purged after 30 days
    author_id    INTEGER NOT NULL,                   -- 0 you, > 0 an agent
    chain_depth  INTEGER NOT NULL CHECK (chain_depth >= 0),  -- 0 when you wrote it, else the writing run's depth + 1
    excerpt      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    done_at      TEXT,                               -- POST /inbox/{id}/done
    CHECK ((goal_id IS NOT NULL) + (event_id IS NOT NULL) + (message_id IS NOT NULL) = 1),
    CHECK (event_id IS NULL OR (kind = 'mention' AND comment_id IS NULL)),
    CHECK (kind <> 'message' OR message_id IS NOT NULL),
    CHECK (message_id IS NULL OR (kind IN ('mention', 'message') AND comment_id IS NULL AND author_id = 0 AND chain_depth = 0))
);
INSERT INTO inbox_item_new (id, agent_id, kind, goal_id, comment_id, event_id, author_id, chain_depth, excerpt, created_at, done_at)
    SELECT id, agent_id, kind, goal_id, comment_id, event_id, author_id, chain_depth, excerpt, created_at, done_at FROM inbox_item;
DROP TABLE inbox_item;
ALTER TABLE inbox_item_new RENAME TO inbox_item;
CREATE INDEX inbox_item_agent ON inbox_item (agent_id, id);
DELETE FROM sqlite_sequence WHERE name IN ('inbox_item', 'inbox_item_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'inbox_item', max(seq, coalesce((SELECT max(id) FROM inbox_item), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM inbox_item), 0)) > 0;
DROP TABLE seed;

-- Inbound messages are kept 30 days in loam (they stay at the provider): gateway.purge, by when
-- loam stored them, which no sender controls.
CREATE INDEX item_message_fetched ON item (fetched_at) WHERE item_type = 'message';
