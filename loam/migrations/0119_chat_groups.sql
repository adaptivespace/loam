-- Chat groups (ADR 0020's amendment): yours alone, named, never tied to an agent, ordered by their chats (no
-- position). A name is 1 to 80 characters, unique among groups by its casefold, which loam.chat checks in the write
-- (COLLATE NOCASE folds ASCII only). Ids never reused (docs/DESIGN.md).
CREATE TABLE chat_group (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    created_at  TEXT NOT NULL
);

-- A chat is in at most one group; null is Ungrouped, where every chat starts. Deleting a group moves its chats, archived
-- ones too, to Ungrouped in the delete's own statement, and never deletes one. Nothing an agent reads looks at it.
ALTER TABLE conversation ADD COLUMN group_id INTEGER REFERENCES chat_group (id) ON DELETE SET NULL;
CREATE INDEX conversation_group ON conversation (group_id);
