-- Deleting a document. On a Readwise library the delete goes through the outbox (ADR 0014), as a highlight's
-- does: a new action, `delete_document`, with no highlight, Reader's document delete (which takes its highlights and
-- their notes). While it waits the document is hidden in loam (loam.reading._ITEMS) and its highlights' changes wait
-- behind it; once Readwise has it, the document and all of its items go. One per document.
--
-- SQLite can't change a CHECK, so reading_outbox is rebuilt, keeping its ids and its sequence (docs/DESIGN.md), as 0043 did.
-- Foreign keys are off while this runs and checked before it commits (db.migrate); nothing points at this table.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'reading_outbox'), 0) AS seq;
CREATE TABLE reading_outbox_new (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,             -- also the order the outbox is worked in
    source_id         INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    document_id       TEXT NOT NULL,                                 -- Readwise's id of the document
    highlight_id      TEXT,                                          -- Readwise's id; NULL for a create until it's made, and a document's delete
    action            TEXT NOT NULL CHECK (action IN ('create', 'update', 'delete', 'delete_document')),
    content           TEXT,                                          -- a create's passage, as sent
    notes             TEXT,                                          -- a create's or an update's note
    state             TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'failed')),
    error             TEXT,                                          -- why it failed, or why the last try didn't go
    sent_at           TEXT,                                          -- a create's or a delete's first send: from then on it may be there (or gone)
    created_at        TEXT NOT NULL,
    replaces          TEXT,                                          -- 0051: the highlight an edited passage's create replaces
    replaced_content  TEXT,
    replaced_offset   INTEGER,
    tags_json         TEXT,
    CHECK ((action = 'create') = (content IS NOT NULL)),
    CHECK (action IN ('create', 'delete_document') OR highlight_id IS NOT NULL),
    CHECK (action != 'delete_document' OR highlight_id IS NULL)
);
INSERT INTO reading_outbox_new (id, source_id, document_id, highlight_id, action, content, notes, state, error, sent_at, created_at, replaces,
                                replaced_content, replaced_offset, tags_json)
    SELECT id, source_id, document_id, highlight_id, action, content, notes, state, error, sent_at, created_at, replaces,
           replaced_content, replaced_offset, tags_json FROM reading_outbox;
DROP TABLE reading_outbox;
ALTER TABLE reading_outbox_new RENAME TO reading_outbox;
CREATE INDEX reading_outbox_source ON reading_outbox (source_id, state, id);
CREATE INDEX reading_outbox_document ON reading_outbox (document_id);
CREATE UNIQUE INDEX reading_outbox_highlight ON reading_outbox (highlight_id) WHERE highlight_id IS NOT NULL;  -- one each
CREATE UNIQUE INDEX reading_outbox_document_delete ON reading_outbox (source_id, document_id) WHERE action = 'delete_document';  -- one each
DELETE FROM sqlite_sequence WHERE name IN ('reading_outbox', 'reading_outbox_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'reading_outbox', max(seq, coalesce((SELECT max(id) FROM reading_outbox), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM reading_outbox), 0)) > 0;
DROP TABLE seed;
