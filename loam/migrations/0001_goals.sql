-- Goals and tags. Dates are ISO 'YYYY-MM-DD'; timestamps are ISO-8601 UTC ('...Z').

CREATE TABLE goal (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    notes_md      TEXT NOT NULL DEFAULT '',
    horizon       TEXT CHECK (horizon IN ('day', 'week', 'month', 'quarter', 'year', 'decade', 'life')),
    period_start  TEXT,
    start_time    TEXT CHECK (start_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    end_time      TEXT CHECK (end_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    color         TEXT CHECK (color IN ('#ecce32', '#df496d', '#92ce14', '#278dea', '#955be0', '#f2713a')),
    done_date     TEXT,
    sort_period   REAL NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    modified_at   TEXT NOT NULL,
    created_by    TEXT NOT NULL,
    modified_by   TEXT NOT NULL,
    deleted_at    TEXT,
    -- life has no period; every other horizon has one. NULL horizon is reserved for checklist subgoals (P2).
    CHECK ((horizon IS NULL OR horizon = 'life') = (period_start IS NULL)),
    CHECK (start_time IS NULL OR horizon = 'day'),
    CHECK (end_time IS NULL OR (start_time IS NOT NULL AND end_time > start_time))
);

CREATE INDEX goal_window ON goal (horizon, period_start, sort_period) WHERE deleted_at IS NULL;
CREATE INDEX goal_modified ON goal (modified_at);
CREATE INDEX goal_deleted ON goal (deleted_at) WHERE deleted_at IS NOT NULL;

CREATE TABLE tag (
    id       INTEGER PRIMARY KEY,
    key      TEXT NOT NULL UNIQUE,   -- lowercase
    display  TEXT NOT NULL,
    pinned   INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    badge    TEXT,
    sort     REAL NOT NULL DEFAULT 0
);
