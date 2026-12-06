-- Merging two contacts (ADR 0065 §1): the audit of each merge. Kept for good, by ids only: which contact
-- stayed and which went (its id now an alias, contact_alias.merge_id), the suggestion it settled, the side each detail
-- came from, and the ids of everything it moved or settled. `snapshot_json` holds both contacts as they were, every
-- field and tag, for an undo (PR 4): cleared after 30 days by the daily purge, and at once when either contact, or one
-- merged into it, is deleted, so no deleted contact's details outlive the delete here. No foreign keys: the audit
-- outlives the contacts it names.
CREATE TABLE contact_merge (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kept_id        TEXT NOT NULL,       -- the contact that stayed
    removed_id     TEXT NOT NULL,       -- the contact merged into it, an alias since
    review_id      INTEGER,             -- the suggestion in your Inbox it settled, if it came from one
    merged_at      TEXT NOT NULL,
    fields_json    TEXT NOT NULL,       -- per detail, the id of the side it took; context_md: "joined" or "edited"
    moved_json     TEXT NOT NULL,       -- ids only: entries moved, tags added, decisions settled, matches' candidates before, aliases re-pointed
    snapshot_json  TEXT,                -- both contacts as they were, and the context the merge wrote (`written`); NULL once purged
    undone_at      TEXT,                -- PR 4's undo
    undo_json      TEXT,                -- PR 4's undo: what it left as it was, and why
    CHECK (kept_id <> removed_id),
    CHECK ((undone_at IS NULL) = (undo_json IS NULL))
);
CREATE INDEX contact_merge_kept ON contact_merge (kept_id);
CREATE INDEX contact_merge_removed ON contact_merge (removed_id);
