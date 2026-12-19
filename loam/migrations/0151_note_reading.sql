-- A note's Reader sources outside the ingest's ledger (ADR 0073, #119): one row per write that named a document
-- (from_reading), or per link you approved in the backfill (scripts/link-reading-sources.sh: agent_id, run_id and commit_sha
-- null). The ledger keeps the curator's reports; this keeps only "this note came from that article". AUTOINCREMENT: ids
-- never reused. Rows stay when a vault is deleted, as the ledger's and note_log's do: vault ids are never reused.
CREATE TABLE note_reading (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_id         INTEGER NOT NULL,
    path             TEXT NOT NULL,
    document_id      TEXT NOT NULL,
    title            TEXT,              -- the document's title when recorded, kept for once it's gone
    highlights_json  TEXT NOT NULL DEFAULT '[]',
    agent_id         INTEGER,
    run_id           INTEGER,
    commit_sha       TEXT,
    at               TEXT NOT NULL
);
CREATE INDEX note_reading_note ON note_reading (vault_id, path);
