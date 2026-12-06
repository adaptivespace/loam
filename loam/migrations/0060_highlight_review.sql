-- The daily review of your highlights (ADR 0031, loam.review): loam's own, never sent to Readwise, never read
-- by an agent. Both tables start empty: a highlight gets its row when you first answer it.

-- When each highlight comes back. By the highlight's item (an item keeps its id through the detach, which changes
-- only its integration's kind): a highlight or document that leaves loam takes its row with it, as its share links
-- and search entries go.
CREATE TABLE highlight_review (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id        INTEGER NOT NULL UNIQUE REFERENCES item (id) ON DELETE CASCADE,  -- the highlight's `hl:<id>` item
    due            TEXT NOT NULL,                                                -- a date in loam's timezone
    interval_days  INTEGER NOT NULL CHECK (interval_days BETWEEN 1 AND 180),
    reviewed_on    TEXT NOT NULL,                                                -- the day of the last answer
    times          INTEGER NOT NULL DEFAULT 1,
    excluded       INTEGER NOT NULL DEFAULT 0 CHECK (excluded IN (0, 1))        -- Not again; Put back clears it
);

-- Today's set, picked on the first look of the day and kept: its highlights' item ids in order (one more adds to
-- them), and the last answer, to undo it (`undo_json`: the item and its row as it was, null when it had none).
-- Only today's row is kept. How far you got is each highlight's `reviewed_on`.
CREATE TABLE review_day (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    day         TEXT NOT NULL UNIQUE,
    items_json  TEXT NOT NULL,
    undo_json   TEXT
);

-- How many highlights a day (Settings → Reader): yours, on your row.
ALTER TABLE owner ADD COLUMN review_daily INTEGER NOT NULL DEFAULT 5 CHECK (review_daily BETWEEN 1 AND 20);
