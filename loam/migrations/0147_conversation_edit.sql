-- A change in place (#87, ADR 0046's amendment): you select text in a note and ask your chief of staff to change it;
-- the request is a conversation marked `edit`, set in its own INSERT and never changed. It stays out of Chat's list,
-- search and agent memory (loam.chat), and is deleted after 30 days (chat.purge); the run log keeps its run and cost.
-- No CHECK: 0 or 1, as loam.chat writes it.
ALTER TABLE conversation ADD COLUMN edit INTEGER NOT NULL DEFAULT 0;

-- Search (migration 0059) indexes neither an edit conversation nor its messages: the views say so, which the triggers
-- and search.rebuild both read. A conversation's insert trigger reads its row as inserted, `edit` already set.
DROP VIEW search_conversation;
CREATE VIEW search_conversation AS
    SELECT 'conversation' AS kind, id AS ref, title, '' AS body FROM conversation WHERE NOT edit;
DROP VIEW search_chat_message;
CREATE VIEW search_chat_message AS
    SELECT 'chat_message' AS kind, id AS ref, '' AS title, text AS body FROM chat_message
    WHERE text <> '' AND conversation_id NOT IN (SELECT id FROM conversation WHERE edit);
