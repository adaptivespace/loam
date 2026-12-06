-- Feeds (ADR 0029): each feed is a source of the one `reader-feeds` integration; this is what each one brought
-- in, by entry, so an entry comes into the library once: a second fetch, a changed entry or a document you deleted
-- never makes another. An entry older than the latest 10 when you subscribed is here too, with no document.
CREATE TABLE reader_feed_entry (
    source_id    INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    entry        TEXT NOT NULL,                  -- sha256 of its guid or Atom id, else its link (loam.integrations.reader_feeds.entry_key)
    document_id  TEXT,                           -- the library document it became; NULL: skipped when you subscribed
    at           TEXT NOT NULL,
    PRIMARY KEY (source_id, entry)
) WITHOUT ROWID;
