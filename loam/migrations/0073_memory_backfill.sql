-- Memory, the migration: your past words, sent once by scripts/memory-backfill.sh (docs/OPERATIONS.md L14) through
-- loam.memory.yours as if written today, wait beside today's. `backfill` marks them, so the memory job posts today's
-- words and memories first, then at most BACKFILL_SENDS backfilled words a tick, oldest first; Settings → Sources →
-- Memory counts them ("Backfill: 340 of 1,200 sent").
ALTER TABLE memory_message ADD COLUMN backfill INTEGER NOT NULL DEFAULT 0 CHECK (backfill IN (0, 1));
ALTER TABLE memory ADD COLUMN backfill INTEGER NOT NULL DEFAULT 0 CHECK (backfill IN (0, 1));
