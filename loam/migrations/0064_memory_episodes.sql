-- Memory, Phase 2: a run's episode, a short dated account of what it did and for whom, goes to Honcho
-- as its agent's message instead of its summary becoming a memory. The agent hands it over during the run
-- (PUT /api/v1/memory/episode, the last one wins); the run's end settles it: its session (its own, agent-<id>-run-<run
-- id>), its mark (the run or the agent was restricted) and its date. Then it waits here with its text until the memory
-- job posts it (loam.memory.work); then the text goes and Honcho's id comes. A posted row stays until its agent's
-- memories are deleted. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE memory_episode (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL UNIQUE,              -- the run it tells of, one each
    agent_id    INTEGER NOT NULL,                     -- whose peer posts it, agent-<id>
    session     TEXT,                                 -- Honcho's session, agent-<id>-run-<run id>, set when the run ends; NULL while it runs
    honcho_id   TEXT UNIQUE,                          -- Honcho's message id; NULL while it waits
    restricted  INTEGER NOT NULL DEFAULT 0 CHECK (restricted IN (0, 1)),
    created_at  TEXT,                                 -- when the run ended, as Honcho is told; NULL while it runs
    kept_at     TEXT NOT NULL,                        -- when the agent last handed it over: the purge counts from it
    text        TEXT                                  -- only while it waits
);
CREATE INDEX memory_episode_waiting ON memory_episode (id) WHERE honcho_id IS NULL;
CREATE INDEX memory_episode_agent ON memory_episode (agent_id);
