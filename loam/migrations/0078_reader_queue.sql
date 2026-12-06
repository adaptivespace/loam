-- Add to knowledge (ADR 0019 "A Reader document as a source"): articles you send from the Reader for the curator
-- to file, as a source of its ingest job.

-- The vault a job's Reader sources are filed in; none: the job takes none. One job at most has one (loam.ingest._save),
-- so a queued document is that job's. In its own column, not in `sources_json`: a Reader source has no vault or patterns.
ALTER TABLE ingest_job ADD COLUMN reader_vault_id INTEGER;

-- The queue: yours alone (owner-only routes). A document is here while it waits for the curator's report, with what you
-- said about it. `run_id` is the run that took it, and while that run lasts Undo is refused; a run that ends without
-- reporting leaves the row, to be taken again. `served_*` is what that run was given: its report is checked against it,
-- so a highlight or the document going meanwhile doesn't refuse it. No id of its own: Reader's document id is the key,
-- and it's never reused.
CREATE TABLE reader_queue (
    document_id  TEXT PRIMARY KEY,
    reason       TEXT NOT NULL DEFAULT '',  -- why it matters, in your words; data, as the article is
    queued_at    TEXT NOT NULL,
    run_id       INTEGER,                   -- the run that took it; no foreign key, as a run's own audit has none
    served_reason TEXT,                     -- the reason that run read
    served_highlights_json TEXT             -- the ids of the highlights that run read
);

-- A Reader source in the ledger: the same row as a note's, keyed by its document instead of a path. `sha` is the
-- version it read (its text, highlights and notes, and reason), so a document added again after a change is a source
-- again. `vault_id` is the vault it was filed in and `path` its id: the columns' NOT NULL and the ledger's unique key
-- stay as they are, rebuilding this table for a pair of columns is not worth what could go wrong.
ALTER TABLE ingest ADD COLUMN document_id TEXT;
ALTER TABLE ingest ADD COLUMN title TEXT;  -- the document's title when reported, kept for Needs you and once it's gone
ALTER TABLE ingest ADD COLUMN source_reason TEXT;  -- why it matters, as the version reported had it: adding it again with none keeps this
CREATE INDEX ingest_document ON ingest (job_id, document_id) WHERE document_id IS NOT NULL;
