-- Kindle's push (ADR 0034 §4 and §5): the push tokens, what the document-with-highlights shape keeps to update a
-- highlight it holds and to mark one deleted at its source, and a push's line in the sync log.

-- A push token (`loampush_…`, loam.integrations.push): one integration's, stored as its sha256 only, shown once,
-- revocable. Several per integration (a browser each); they go with it.
CREATE TABLE push_token (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    prefix          TEXT NOT NULL,                   -- loampush_ and four characters: enough to tell two apart
    token_hash      TEXT NOT NULL UNIQUE,
    created_at      TEXT NOT NULL,
    last_used_at    TEXT,
    last_used_ip    TEXT
);
CREATE INDEX push_token_integration ON push_token (integration_id);

-- A highlight's outside key knows where it is (loam.integrations.highlighted): its document (`doc:<ULID>`), its passage
-- and its location as they came. So a highlight you deleted is known by its place too, when another way brings it with
-- a key of its own (Kindle's push, after Readwise's books): it stays deleted. `seen_json`: what the way last gave of the
-- fields a sync updates ({"notes": …}), so your edit in loam wins over it.
ALTER TABLE reading_origin ADD COLUMN document TEXT;
ALTER TABLE reading_origin ADD COLUMN passage TEXT;
ALTER TABLE reading_origin ADD COLUMN location NUMERIC;
ALTER TABLE reading_origin ADD COLUMN seen_json TEXT;
-- The highlights brought before (the import) that are still there: their place, from the item. One deleted before
-- this migration has no place to be known by.
UPDATE reading_origin SET
    document = (SELECT 'doc:' || json_extract(i.data_json, '$.parent_id') FROM item i WHERE i.source_id = reading_origin.source_id AND i.remote_key = reading_origin.item_key),
    passage = (SELECT json_extract(i.data_json, '$.content') FROM item i WHERE i.source_id = reading_origin.source_id AND i.remote_key = reading_origin.item_key),
    location = (SELECT json_extract(i.data_json, '$.location') FROM item i WHERE i.source_id = reading_origin.source_id AND i.remote_key = reading_origin.item_key)
    WHERE item_key LIKE 'hl:%';
CREATE INDEX reading_origin_document ON reading_origin (source_id, document);

-- A document's full listing of highlights at its source, as a sync walks it page by page (Kindle's notebook): the page
-- it expects next, the keys listed so far, and what the last whole listing didn't list (the guard's, as
-- store._keep_only's pending_deletes_json). Keyed as reading_origin is: the way and the document's key there (an ASIN).
CREATE TABLE reading_listing (
    source_id    INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,  -- the library's source
    way          TEXT NOT NULL,
    natural_key  TEXT NOT NULL,
    expect       TEXT,                           -- the next page's token; NULL: no listing under way
    broken       INTEGER NOT NULL DEFAULT 0 CHECK (broken IN (0, 1)),  -- a page came out of order: this listing marks nothing
    listed_json  TEXT NOT NULL DEFAULT '[]',
    missed_json  TEXT,
    at           TEXT NOT NULL,
    PRIMARY KEY (way, natural_key)
) WITHOUT ROWID;

-- A push's line in its integration's sync log (trigger 'push', ADR 0034 §4). As migration 74 did: SQLite can't change
-- a CHECK, so integration_log is rebuilt, keeping its ids and its sequence (docs/DESIGN.md).
CREATE TEMP TABLE seed AS SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'integration_log'), 0) AS seq;
CREATE TABLE integration_log_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    at              TEXT NOT NULL,
    trigger         TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'write', 'agent', 'import', 'push')),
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
