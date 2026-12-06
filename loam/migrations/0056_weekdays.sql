-- Weekdays: a day goal can repeat Monday to Friday, `weekdays`. SQLite can't change a CHECK, so goal is rebuilt as
-- it stands, keeping every row and id, with only recur_freq's CHECK wider; then its indexes, and the search index's view
-- and triggers on it (0034), are made again as they were. search_doc keeps its rows: copying them over fires nothing.
-- Foreign keys are off while this runs and checked before it commits (db.migrate); nothing declares one to goal.
DROP VIEW search_goal;  -- it names goal, so the rename below would refuse while goal is gone
CREATE TABLE goal_new (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    notes_md        TEXT NOT NULL DEFAULT '',
    horizon         TEXT CHECK (horizon IN ('day', 'week', 'month', 'quarter', 'year', 'life')),
    period_start    TEXT,
    start_time      TEXT CHECK (start_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    end_time        TEXT CHECK (end_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    color           TEXT CHECK (color IN ('#ecce32', '#df496d', '#92ce14', '#278dea', '#955be0', '#f2713a')),
    done_date       TEXT,
    sort_period     REAL NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    modified_at     TEXT NOT NULL,
    deleted_at      TEXT,
    parent_id       TEXT,
    sort_parent     REAL NOT NULL DEFAULT 0,
    restore_json    TEXT,
    recur_freq      TEXT CHECK (recur_freq IN ('daily', 'weekdays', 'weekly', 'monthly', 'yearly')),
    recur_until     TEXT,      -- inclusive, compared with an occurrence's original period start
    recur_anchor    TEXT,      -- the date the rule counts from, so monthly on the 31st stays the 31st
    series_root_id  TEXT,      -- set on segments created by "this and following"; NULL on the root
    copied_from     TEXT,
    done_auto       INTEGER NOT NULL DEFAULT 0 CHECK (done_auto IN (0, 1)),
    created_by_id   INTEGER NOT NULL DEFAULT 0,
    modified_by_id  INTEGER NOT NULL DEFAULT 0,
    assignee_id     INTEGER REFERENCES agent (id),
    -- life has no period; every other horizon has one. NULL horizon is reserved for checklist subgoals (P2).
    CHECK ((horizon IS NULL OR horizon = 'life') = (period_start IS NULL)),
    CHECK (start_time IS NULL OR horizon = 'day'),
    CHECK (end_time IS NULL OR (start_time IS NOT NULL AND end_time > start_time))
);
INSERT INTO goal_new (id, title, notes_md, horizon, period_start, start_time, end_time, color, done_date, sort_period, created_at,
                      modified_at, deleted_at, parent_id, sort_parent, restore_json, recur_freq, recur_until, recur_anchor,
                      series_root_id, copied_from, done_auto, created_by_id, modified_by_id, assignee_id)
    SELECT id, title, notes_md, horizon, period_start, start_time, end_time, color, done_date, sort_period, created_at,
           modified_at, deleted_at, parent_id, sort_parent, restore_json, recur_freq, recur_until, recur_anchor,
           series_root_id, copied_from, done_auto, created_by_id, modified_by_id, assignee_id FROM goal;
DROP TABLE goal;
ALTER TABLE goal_new RENAME TO goal;

CREATE INDEX goal_window ON goal (horizon, period_start, sort_period) WHERE deleted_at IS NULL;
CREATE INDEX goal_modified ON goal (modified_at);
CREATE INDEX goal_deleted ON goal (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE INDEX goal_parent ON goal (parent_id, sort_parent) WHERE parent_id IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX goal_series ON goal (horizon, period_start) WHERE recur_freq IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX goal_segments ON goal (series_root_id) WHERE series_root_id IS NOT NULL;
CREATE INDEX goal_copied_from ON goal (copied_from) WHERE copied_from IS NOT NULL;
CREATE INDEX goal_assignee ON goal (assignee_id) WHERE assignee_id IS NOT NULL;

CREATE VIEW search_goal AS
    SELECT 'goal' AS kind, id AS ref, title, coalesce(notes_md, '') AS body FROM goal WHERE deleted_at IS NULL;
CREATE TRIGGER search_goal_insert AFTER INSERT ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_goal WHERE ref = new.id;
END;
CREATE TRIGGER search_goal_update AFTER UPDATE OF title, notes_md, deleted_at ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_goal WHERE ref = new.id;
END;
CREATE TRIGGER search_goal_delete AFTER DELETE ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = old.id;
END;
