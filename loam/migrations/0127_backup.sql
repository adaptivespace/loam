-- loam's own backups (loam.backups): when it takes them and how many it keeps (Settings → General → Backups),
-- and how the last one went, shown there and as Setup's Backups item. One row; the backups themselves are files in the
-- folder mounted at /backups (LOAM_BACKUP_DIR).
CREATE TABLE backup (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    at      TEXT NOT NULL DEFAULT '03:00' CHECK (at GLOB '[0-2][0-9]:[0-5][0-9]'),  -- HH:MM, loam's timezone, every day
    keep    INTEGER NOT NULL DEFAULT 14 CHECK (keep BETWEEN 1 AND 365),             -- its own backups kept, the newest
    ran_at  TEXT,   -- when the last one started, ISO-8601 UTC, ms; NULL: none yet
    file    TEXT,   -- the database copy it made, its name in the folder; NULL when it made none
    error   TEXT    -- what went wrong, in plain words; NULL when it worked
);

INSERT INTO backup (id) VALUES (1);
