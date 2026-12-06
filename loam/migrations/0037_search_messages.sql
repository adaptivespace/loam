-- Systemwide search (ADR 0017): what loam keeps of a channel's messages (loam.inbound) in the index of
-- migration 34: the subject, then the sender and the snippet. No live search at the provider, and no body: loam keeps
-- none. A message leaves the index with its item: the gateway's purge after 30 days, a resync, its account deleted.
-- `ref` is the item's id.

CREATE VIEW search_message AS
    SELECT 'message' AS kind, id AS ref, title,
           coalesce(json_extract(data_json, '$.sender.address') || char(10), '') || coalesce(json_extract(data_json, '$.snippet'), '') AS body
    FROM item WHERE item_type = 'message';

CREATE TRIGGER search_message_insert AFTER INSERT ON item WHEN new.item_type = 'message' BEGIN
    DELETE FROM search_doc WHERE kind = 'message' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_message WHERE ref = new.id;
END;
CREATE TRIGGER search_message_update AFTER UPDATE OF title, data_json ON item WHEN new.item_type = 'message' BEGIN
    DELETE FROM search_doc WHERE kind = 'message' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_message WHERE ref = new.id;
END;
CREATE TRIGGER search_message_delete AFTER DELETE ON item WHEN old.item_type = 'message' BEGIN
    DELETE FROM search_doc WHERE kind = 'message' AND ref = old.id;
END;

INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_message;
