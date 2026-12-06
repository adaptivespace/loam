-- Agent memory, part 2 (ADR 0018): loam's record of each memory, by Honcho's conclusion id, since a conclusion
-- carries no metadata: whose it is, where it came from, and whether it's restricted. A conclusion recall finds
-- without a record here (made before this migration) counts as restricted. A memory loam makes itself waits here
-- with its text until the scheduler writes it to Honcho (loam.memory.work); then the text goes and the conclusion id
-- comes. No foreign keys, like memory_log: an agent's rows outlive it until a later change deletes them with its memories.
-- AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE memory (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id       INTEGER NOT NULL,                   -- the observer peer, agent-<id>
    conclusion_id  TEXT UNIQUE,                        -- Honcho's; NULL while it waits to be written
    source         TEXT NOT NULL CHECK (source IN ('agent', 'message', 'comment', 'run')),
    run_id         INTEGER,                            -- agent: the run it remembered in (NULL: its own token); run: the run summed up
    message_id     INTEGER,                            -- message: the item it arrived as
    comment_id     TEXT,                               -- comment: yours, on a goal the agent follows
    restricted     INTEGER NOT NULL CHECK (restricted IN (0, 1)),
    created_at     TEXT NOT NULL,
    text           TEXT                                -- only while it waits
);
CREATE INDEX memory_agent ON memory (agent_id, id);
CREATE INDEX memory_waiting ON memory (id) WHERE conclusion_id IS NULL;

-- The run has seen private data: its agent was restricted when it started or while it ran, or it recalled a restricted
-- memory. It stays restricted until it ends, however its agent's access is narrowed meanwhile.
ALTER TABLE agent_run ADD COLUMN restricted INTEGER NOT NULL DEFAULT 0;
UPDATE agent_run SET restricted = 1 WHERE status = 'running';  -- a run in progress at deploy may have read private data: fail closed
