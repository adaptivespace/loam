-- Chat memories (ADR 0020's amendment): your chat messages become memories of the agent you addressed, with
-- the source 'chat'. `conversation_id` keeps which chat each came from, so deleting that chat drops one still waiting to
-- be written, in its own transaction; no foreign key, like the rest of `memory`: a written one outlives its chat. SQLite
-- can't change a CHECK, so the table is rebuilt, keeping every row, id and sequence (docs/DESIGN.md), as migration 38 does.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'memory'), 0) AS seq;

CREATE TABLE memory_new (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id         INTEGER NOT NULL,                 -- the observer peer, agent-<id>
    conclusion_id    TEXT UNIQUE,                      -- Honcho's; NULL while it waits to be written
    source           TEXT NOT NULL CHECK (source IN ('agent', 'message', 'comment', 'run', 'chat')),
    run_id           INTEGER,                          -- agent: the run it remembered in (NULL: its own token); run: the run summed up
    message_id       INTEGER,                          -- message: the item it arrived as
    comment_id       TEXT,                             -- comment: yours, on a goal the agent follows
    restricted       INTEGER NOT NULL CHECK (restricted IN (0, 1)),
    created_at       TEXT NOT NULL,
    text             TEXT,                             -- only while it waits
    backfill         INTEGER NOT NULL DEFAULT 0 CHECK (backfill IN (0, 1)),
    conversation_id  TEXT                              -- chat: the conversation it came from
);
INSERT INTO memory_new (id, agent_id, conclusion_id, source, run_id, message_id, comment_id, restricted, created_at, text, backfill)
    SELECT id, agent_id, conclusion_id, source, run_id, message_id, comment_id, restricted, created_at, text, backfill FROM memory;
DROP TABLE memory;
ALTER TABLE memory_new RENAME TO memory;
CREATE INDEX memory_agent ON memory (agent_id, id);
CREATE INDEX memory_waiting ON memory (id) WHERE conclusion_id IS NULL;

DELETE FROM sqlite_sequence WHERE name IN ('memory', 'memory_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'memory', max(seq, coalesce((SELECT max(id) FROM memory), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM memory), 0)) > 0;
DROP TABLE seed;
