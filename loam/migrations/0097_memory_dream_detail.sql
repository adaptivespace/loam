-- What Settings → Sources → Memory says of each night's dream, kept with its outcome: the sync log said it too,
-- but that keeps 200 rows per integration, so a night's line is trimmed by the syncs after it. Both empty for the rows
-- before this migration, which the page shows by their outcome alone.
ALTER TABLE memory_dream ADD COLUMN conclusions INTEGER;  -- scheduled: Honcho's new explicit conclusions since the last dream
ALTER TABLE memory_dream ADD COLUMN reason TEXT;          -- refused: why, as the log said it (dreams off in Honcho, or the 4xx)
