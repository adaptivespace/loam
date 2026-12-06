-- Where a document or highlight of the library came from, by the keys its way in knows it by (ADR 0034 §3): the
-- shape that brings in documents with highlights (loam.integrations.highlighted) gives each a ULID of loam's own
-- (`doc:<ULID>`, `hl:<ULID>`) and keeps the outside key here. Kept after the item is deleted, as reader_feed_entry
-- (migration 53) keeps a feed's entries: a second run finds the key and brings nothing back, and no id is reused. Ways:
-- `readwise-v2` (Readwise's books, `book:<id>`, and their highlights, `hl:<id>`) and `kindle` (a book's ASIN, which the
-- Kindle extension, finds it by).
CREATE TABLE reading_origin (
    source_id    INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,  -- the library's source
    way          TEXT NOT NULL,
    natural_key  TEXT NOT NULL,
    item_key     TEXT NOT NULL,                  -- the item's key in that source: doc:<ULID> or hl:<ULID>
    at           TEXT NOT NULL,
    PRIMARY KEY (way, natural_key)
) WITHOUT ROWID;
-- An item's outside keys, from the item: what the Kindle push asks of a book it adopts (its ASIN, by its doc: key) and
-- of a highlight it matches, deleted in loam or not.
CREATE INDEX reading_origin_item ON reading_origin (source_id, item_key);

-- A one-time import's line in its integration's sync log (trigger 'import', ADR 0034 §4). SQLite can't change a CHECK,
-- so integration_log is rebuilt, keeping its ids and its sequence (docs/DESIGN.md), as migration 38 did.
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'integration_log'), 0) AS seq;
CREATE TABLE integration_log_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    at              TEXT NOT NULL,
    trigger         TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'write', 'agent', 'import')),
    action          TEXT NOT NULL CHECK (action IN ('sync', 'write', 'discover', 'memory')),
    outcome         TEXT NOT NULL CHECK (outcome IN ('ok', 'warning', 'error', 'conflict')),
    counts_json     TEXT,                                    -- {added, updated, deleted, unchanged}
    message         TEXT,                                    -- scrubbed of secret values
    details_json    TEXT,                                    -- warnings, per-source results, a conflict's rejected fields
    acknowledged    INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
    principal_id    INTEGER                                  -- who caused a write (docs/DESIGN.md); shown as " by <name>"
);
INSERT INTO integration_log_new (id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id)
    SELECT id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id FROM integration_log;
DROP TABLE integration_log;
ALTER TABLE integration_log_new RENAME TO integration_log;
CREATE INDEX integration_log_at ON integration_log (integration_id, at);
DELETE FROM sqlite_sequence WHERE name IN ('integration_log', 'integration_log_new');
INSERT INTO sqlite_sequence (name, seq) SELECT 'integration_log', max(seq, coalesce((SELECT max(id) FROM integration_log), 0)) FROM seed
    WHERE max(seq, coalesce((SELECT max(id) FROM integration_log), 0)) > 0;
DROP TABLE seed;
