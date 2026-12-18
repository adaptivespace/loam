-- Working through the notes you had (#95, ADR 0019's amendment 2026-12-18 "The notes you had, at your pace"): the notes
-- a job's ledger marked as there before (run -1, loam.ingest.BEFORE) are its backlog; these say whether and how fast it
-- is worked through. Which notes are done is the ledger's, as for any source: nothing else is stored per note.
-- `backlog_pace`: NULL, only new and changed notes (the backlog is empty); 0, all of them now; else that many each day.
-- `backlog_at`: when you last chose (NULL: never asked); a run since then that failed is said, with Try again.
-- Columns added, no table rebuilt: every id and sequence stays as it is.
ALTER TABLE ingest_job ADD COLUMN backlog_pace INTEGER CHECK (backlog_pace IS NULL OR backlog_pace >= 0);
ALTER TABLE ingest_job ADD COLUMN backlog_at TEXT;
