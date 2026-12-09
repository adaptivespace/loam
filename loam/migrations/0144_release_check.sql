-- Settings → About's check for a newer release (loam.releases, ADR 0069): whether it's on, and what the last check
-- found. One row.
CREATE TABLE release_check (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    enabled    INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),  -- on by default; About switches it off
    checked_at TEXT,  -- when the last check ran, ISO-8601 UTC, ms; NULL: none yet
    error      TEXT,  -- what went wrong with it, in plain words; NULL when it worked
    ok_at      TEXT,  -- when a check last worked; NULL: none has
    latest     TEXT,  -- the latest release's version then, YYYY.MM.N
    actions    TEXT NOT NULL DEFAULT '[]'  -- its actions.txt's blocks then, newest first: JSON [[version, [step, ...]], ...]
);

INSERT INTO release_check (id) VALUES (1);
