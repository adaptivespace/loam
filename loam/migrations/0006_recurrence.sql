-- Recurrence (ADR 0002): a series is a goal row with a rule; occurrences are expanded in memory
-- and only exceptions are stored. "This and following" creates segments that share the root's id, so
-- occurrence ids (recurrence:{rootId}:{originalPeriodStart}) never change.

ALTER TABLE goal ADD COLUMN recur_freq TEXT CHECK (recur_freq IN ('daily', 'weekly', 'monthly', 'yearly'));
ALTER TABLE goal ADD COLUMN recur_until TEXT;      -- inclusive, compared with an occurrence's original period start
ALTER TABLE goal ADD COLUMN recur_anchor TEXT;     -- the date the rule counts from, so monthly on the 31st stays the 31st
ALTER TABLE goal ADD COLUMN series_root_id TEXT;   -- set on segments created by "this and following"; NULL on the root

CREATE INDEX goal_series ON goal (horizon, period_start) WHERE recur_freq IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX goal_segments ON goal (series_root_id) WHERE series_root_id IS NOT NULL;

CREATE TABLE goal_occurrence (
    root_id          TEXT NOT NULL,   -- keyed to the ROOT series, so a split moves no exception rows
    occurrence_date  TEXT NOT NULL,   -- the original period start
    done_date        TEXT,
    skipped          INTEGER NOT NULL DEFAULT 0 CHECK (skipped IN (0, 1)),
    title_override   TEXT,
    notes_override   TEXT,
    moved_to_period  TEXT,            -- moved within the same horizon; the id stays the same
    start_time       TEXT,            -- '' means "no time for this one"
    end_time         TEXT,
    sort_period      REAL,            -- position inside its period, when reordered
    detached_id      TEXT,            -- moved to another horizon: the standalone goal it became (and it's skipped)
    modified_at      TEXT NOT NULL,
    modified_by      TEXT NOT NULL,
    PRIMARY KEY (root_id, occurrence_date)
) WITHOUT ROWID;

CREATE INDEX goal_occurrence_moved ON goal_occurrence (moved_to_period) WHERE moved_to_period IS NOT NULL;
