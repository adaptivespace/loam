-- Notes you add to a chat message with @ (ADR 0046). Each is a copy of the note as you read it when you sent the
-- message, kept as one of the message's files in the attachment store (migration 80), so backups, restores,
-- `loam attachments-check`, the cleanup and deleting the chat cover it as they cover any file of yours; this row says
-- which note it is a copy of. No foreign key to the vault: a deleted vault's ids are never reused, and a copy whose note
-- the run's agent can't read now is handed to no run (loam.chat.files).
CREATE TABLE chat_note (
    attachment_id  TEXT PRIMARY KEY REFERENCES attachment (id) ON DELETE CASCADE,  -- the copy: a file of one of your messages
    vault_id       INTEGER NOT NULL,  -- the vault's integration id
    path           TEXT NOT NULL,     -- the note's path in the vault, as git spells it
    title          TEXT NOT NULL,     -- its title when you added it: what the message's chip says
    etag           TEXT NOT NULL      -- its blob sha then: the version the copy is
) WITHOUT ROWID;
