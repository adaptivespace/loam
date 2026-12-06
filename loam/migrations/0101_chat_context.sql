-- What you add to a chat message with @ (ADR 0046's amendment): a note and now a task, a contact, a Reader
-- document or a highlight. One table for them all, `chat_note` (migration 99) widened with the kind: each row says which
-- item a copy among the message's files is (migration 80's attachment store keeps the copy itself). A note is its vault
-- and path, at a version (its blob sha); any other kind is its id as its read route takes it (loam.chat_items), whose
-- copy's own sha256 is the version, so it has no etag. No foreign key to the item: a deleted one's id is never reused,
-- and a copy whose item the run's agent can't read now is handed to no run (loam.chat.files).
CREATE TABLE chat_context (
    attachment_id  TEXT PRIMARY KEY REFERENCES attachment (id) ON DELETE CASCADE,  -- the copy: a file of one of your messages
    kind           TEXT NOT NULL CHECK (kind IN ('note', 'goal', 'contact', 'article', 'highlight')),
    vault_id       INTEGER,           -- a note's vault (its integration id); null for every other kind
    ref            TEXT NOT NULL,     -- a note's path, as git spells it; else the item's id
    title          TEXT NOT NULL,     -- its title when you added it: what the message's chip says
    etag           TEXT,              -- a note's blob sha then: the version the copy is; null for every other kind
    CHECK ((kind = 'note') = (vault_id IS NOT NULL)),
    CHECK ((kind = 'note') = (etag IS NOT NULL))
) WITHOUT ROWID;
INSERT INTO chat_context (attachment_id, kind, vault_id, ref, title, etag)
    SELECT attachment_id, 'note', vault_id, path, title, etag FROM chat_note;
DROP TABLE chat_note;
