-- Systemwide search (ADR 0017, ADR 0020): your chats in the index of migration 34: a conversation by its
-- title, and each message, yours or an agent's reply, by its text. A turn has no text until its run ends with the
-- reply (loam.chat.ended), so it's indexed then; one that waits or failed isn't. Deleting a conversation deletes its
-- messages (ON DELETE CASCADE), whose triggers take them out too. `ref` is the row's ULID.
-- staff-engineer: two kinds, not the title in every message's document: a title that matches is one hit, not one per
-- message, and a rename rewrites one document. A message's hit is titled by its conversation when it's shown.
-- Yours alone: loam.search never gives these kinds to an agent (search.AGENT_KINDS), whatever its scopes.

CREATE VIEW search_conversation AS
    SELECT 'conversation' AS kind, id AS ref, title, '' AS body FROM conversation;
CREATE VIEW search_chat_message AS
    SELECT 'chat_message' AS kind, id AS ref, '' AS title, text AS body FROM chat_message WHERE text <> '';

CREATE TRIGGER search_conversation_insert AFTER INSERT ON conversation BEGIN
    DELETE FROM search_doc WHERE kind = 'conversation' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_conversation WHERE ref = new.id;
END;
CREATE TRIGGER search_conversation_update AFTER UPDATE OF title ON conversation BEGIN
    DELETE FROM search_doc WHERE kind = 'conversation' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_conversation WHERE ref = new.id;
END;
CREATE TRIGGER search_conversation_delete AFTER DELETE ON conversation BEGIN
    DELETE FROM search_doc WHERE kind = 'conversation' AND ref = old.id;
END;

CREATE TRIGGER search_chat_message_insert AFTER INSERT ON chat_message BEGIN
    DELETE FROM search_doc WHERE kind = 'chat_message' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_chat_message WHERE ref = new.id;
END;
CREATE TRIGGER search_chat_message_update AFTER UPDATE OF text ON chat_message BEGIN
    DELETE FROM search_doc WHERE kind = 'chat_message' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_chat_message WHERE ref = new.id;
END;
CREATE TRIGGER search_chat_message_delete AFTER DELETE ON chat_message BEGIN
    DELETE FROM search_doc WHERE kind = 'chat_message' AND ref = old.id;
END;

-- The conversations you already have.
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_conversation;
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_chat_message;
