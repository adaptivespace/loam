-- A chat about a whole note (ADR 0046's amendment): Ctrl/Cmd+J with nothing selected anchors the chat to the note,
-- its vault, path and version, with no range. The range is null then, both its ends together; `passage` is the note's
-- whole text when it's within a passage's limit (loam.chat.PASSAGE_MAX), so a change to the whole of it may be
-- proposed, and null for a longer note, which is asked about only: edits need a selection. A passage's anchor has its
-- range and its text, as before. Rebuilt, every row kept: SQLite drops a column's NOT NULL only so.
CREATE TABLE chat_anchor_new (
    conversation_id  TEXT PRIMARY KEY REFERENCES conversation (id) ON DELETE CASCADE,
    vault_id         INTEGER NOT NULL,  -- the vault's integration id
    path             TEXT NOT NULL,     -- the note's path in the vault, as git spells it
    range_from       INTEGER CHECK (range_from >= 0),      -- null: the whole note
    range_to         INTEGER CHECK (range_to >= range_from),
    passage          TEXT,              -- the text in that range at that version (the whole note's, when it's short enough)
    etag             TEXT NOT NULL,     -- the note's blob sha the anchor is of
    CHECK ((range_from IS NULL) = (range_to IS NULL)),
    CHECK (range_from IS NULL OR passage IS NOT NULL)  -- a range is never trusted alone
) WITHOUT ROWID;
INSERT INTO chat_anchor_new (conversation_id, vault_id, path, range_from, range_to, passage, etag)
    SELECT conversation_id, vault_id, path, range_from, range_to, passage, etag FROM chat_anchor;
DROP TABLE chat_anchor;
ALTER TABLE chat_anchor_new RENAME TO chat_anchor;
