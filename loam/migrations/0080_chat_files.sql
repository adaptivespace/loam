-- Files in a chat message (ADR 0020's amendment): the attachment store of an earlier issue holds them too, one row per file,
-- the file at <data>/attachments/<id> as a goal's, so backups, restores, `loam attachments-check` and the cleanup cover
-- them as they cover a goal's. A row belongs to a goal (`goal_id`) or to one of your chat messages (`message_id`), never
-- both. Deleting a conversation deletes its messages, and their files' rows with them (loam.chat.delete removes the
-- files). SQLite can't make a column nullable, so the table is rebuilt, keeping every row and id.
CREATE TABLE attachment_new (
    id           TEXT PRIMARY KEY,                    -- ULID, also the file's name on disk; never reused (docs/DESIGN.md)
    goal_id      TEXT,                                -- a goal or an occurrence id, no foreign key (migration 19)
    message_id   TEXT REFERENCES chat_message (id) ON DELETE CASCADE,  -- one of your chat messages
    name         TEXT NOT NULL,                       -- as uploaded, without path separators or control characters
    media_type   TEXT NOT NULL,                       -- as uploaded; downloads are always application/octet-stream
    size         INTEGER NOT NULL CHECK (size >= 0),  -- bytes
    sha256       TEXT NOT NULL,                       -- hex, of the file's bytes
    uploader_id  INTEGER NOT NULL,                    -- a principal id (docs/DESIGN.md): 0 you, > 0 an agent
    created_at   TEXT NOT NULL,
    CHECK ((goal_id IS NULL) <> (message_id IS NULL))
);
INSERT INTO attachment_new (id, goal_id, name, media_type, size, sha256, uploader_id, created_at)
    SELECT id, goal_id, name, media_type, size, sha256, uploader_id, created_at FROM attachment;
DROP TABLE attachment;
ALTER TABLE attachment_new RENAME TO attachment;
CREATE INDEX attachment_goal ON attachment (goal_id, created_at);
CREATE INDEX attachment_message ON attachment (message_id) WHERE message_id IS NOT NULL;
