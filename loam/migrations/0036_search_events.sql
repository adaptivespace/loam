-- Systemwide search (ADR 0017): calendar events in the index of migration 34: the title, then the location
-- and the description. Only what the sync stored, so only the sync window: an event the sync drops leaves the index
-- with its item. `ref` is the item's id. A hidden calendar or a disabled integration keeps its events in the index;
-- loam.search leaves them out of the results, by GET /events' own rule.

CREATE VIEW search_event AS
    SELECT 'event' AS kind, id AS ref, title,
           coalesce(location || char(10), '') || coalesce(json_extract(data_json, '$.description'), '') AS body
    FROM item WHERE item_type = 'event';

CREATE TRIGGER search_event_insert AFTER INSERT ON item WHEN new.item_type = 'event' BEGIN
    DELETE FROM search_doc WHERE kind = 'event' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_event WHERE ref = new.id;
END;
CREATE TRIGGER search_event_update AFTER UPDATE OF title, location, data_json ON item WHEN new.item_type = 'event' BEGIN
    DELETE FROM search_doc WHERE kind = 'event' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_event WHERE ref = new.id;
END;
CREATE TRIGGER search_event_delete AFTER DELETE ON item WHEN old.item_type = 'event' BEGIN
    DELETE FROM search_doc WHERE kind = 'event' AND ref = old.id;
END;

INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_event;
