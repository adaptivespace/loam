-- A pre-loaded memory pack, a pilot (ADR 0064). `preload_memory` is part of the definition (versioned, as
-- keep_memories is), off for every agent: on, an inbox or chat run of an agent that reads your profile gets a small pack
-- of what memory holds on its tasks or your message.
ALTER TABLE agent ADD COLUMN preload_memory INTEGER NOT NULL DEFAULT 0 CHECK (preload_memory IN (0, 1));

-- A run's pack, one row per run that was eligible or had the switch on at its start (loam.runs.start), keyed by the
-- run's own id, never reused. `body` is the exact text handed over, and `sha256` its hash, kept only together: both go
-- 30 days after the run ends (runs.purge), when the agent's memories are deleted, and when a conclusion the pack holds
-- is deleted (memory.delete_memory). `items_json`: each item's source, conclusion id, a person's contact id and size,
-- never its text.
CREATE TABLE run_context (
    run_id      INTEGER NOT NULL REFERENCES agent_run (id),
    outcome     TEXT NOT NULL CHECK (outcome IN ('pending', 'built', 'empty', 'unavailable', 'slow', 'withheld', 'ineligible')),
    body        TEXT,
    sha256      TEXT,
    chars       INTEGER,
    items       INTEGER,
    items_json  TEXT NOT NULL DEFAULT '[]',
    queries     INTEGER,
    ms          INTEGER,
    created_at  TEXT NOT NULL,                     -- when the run started and the row was written
    PRIMARY KEY (run_id),
    CHECK ((body IS NULL) = (sha256 IS NULL)),
    CHECK (body IS NULL OR outcome = 'built')         -- only a built pack has a text
) WITHOUT ROWID;
