-- Your Inbox (ADR 0030): work that isn't on a day, week or month yet, waiting for you to place it on a horizon
-- (which creates the goal) or dismiss it. Called `unplanned` so it never mixes with the agents' inbox (`inbox_item`):
-- nothing here reaches an agent. An entry comes from a source (loam.unplanned.add), once per (source, key); a source
-- closing an open one removes it, so an id is never handed out again (AUTOINCREMENT).
CREATE TABLE unplanned (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    source      TEXT NOT NULL,                   -- the kind of source that brought it
    key         TEXT NOT NULL,                   -- the item's key at that source
    title       TEXT NOT NULL,
    link        TEXT,                            -- http(s) only
    tags_json   TEXT NOT NULL DEFAULT '[]',      -- tag spellings, without '#'
    horizon     TEXT CHECK (horizon IN ('day', 'week', 'month', 'year')),  -- the source's suggestion, if any
    created_at  TEXT NOT NULL,
    state       TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'planned', 'dismissed')),
    goal_id     TEXT,                            -- the goal placing made; no foreign key: goals are purged 30 days after a delete
    CHECK ((state = 'planned') = (goal_id IS NOT NULL)),
    UNIQUE (source, key)
);
CREATE INDEX unplanned_state ON unplanned (state, id);
