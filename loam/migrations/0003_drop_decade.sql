-- Decade is no longer a horizon (decided 2026-10-20). Existing decade goals become life goals, so nothing
-- is lost; then the table is rebuilt so the CHECK no longer admits 'decade' (SQLite can't alter a CHECK).

UPDATE goal SET horizon = 'life', period_start = NULL WHERE horizon = 'decade';

CREATE TABLE goal_new (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL,
    notes_md      TEXT NOT NULL DEFAULT '',
    horizon       TEXT CHECK (horizon IN ('day', 'week', 'month', 'quarter', 'year', 'life')),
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

INSERT INTO goal_new (id, title, notes_md, horizon, period_start, start_time, end_time, color, done_date,
                      sort_period, created_at, modified_at, created_by, modified_by, deleted_at)
SELECT id, title, notes_md, horizon, period_start, start_time, end_time, color, done_date,
       sort_period, created_at, modified_at, created_by, modified_by, deleted_at
FROM goal;

DROP TABLE goal;
ALTER TABLE goal_new RENAME TO goal;

CREATE INDEX goal_window ON goal (horizon, period_start, sort_period) WHERE deleted_at IS NULL;
CREATE INDEX goal_modified ON goal (modified_at);
CREATE INDEX goal_deleted ON goal (deleted_at) WHERE deleted_at IS NOT NULL;
