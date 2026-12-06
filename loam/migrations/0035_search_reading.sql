-- Systemwide search (ADR 0017): Readwise articles and highlights in the index of migration 34.
--
-- An article is its `doc:` item (title, author, site) and its `text:` item (the text, from its sanitised HTML by
-- search_text(), which loam.db registers on every connection loam opens: loam.integrations.html.article_text).
-- Archive's documents have no `text:`: their details only. `ref` is the `doc:` item's id. A highlight is its
-- passage and its note; `ref` its `hl:` item's id. Either part of an article changing rewrites the article's document;
-- the document leaving loam (deleted in Reader, moved to Feed, the integration deleted) takes it out.

CREATE VIEW search_article AS
    SELECT 'article' AS kind, d.id AS ref, d.title AS title,
           coalesce(json_extract(d.data_json, '$.author') || char(10), '') || coalesce(json_extract(d.data_json, '$.site_name') || char(10), '')
           || coalesce((SELECT search_text(json_extract(t.data_json, '$.html')) FROM item t
                        WHERE t.source_id = d.source_id AND t.remote_key = 'text:' || substr(d.remote_key, 5)), '') AS body
    FROM item d WHERE d.item_type = 'reading' AND d.remote_key >= 'doc:' AND d.remote_key < 'doc;';
CREATE VIEW search_highlight AS
    SELECT 'highlight' AS kind, h.id AS ref, '' AS title,
           coalesce(json_extract(h.data_json, '$.content'), '') || char(10) || coalesce(json_extract(h.data_json, '$.notes'), '') AS body
    FROM item h WHERE h.item_type = 'reading' AND h.remote_key >= 'hl:' AND h.remote_key < 'hl;';

-- The article a `doc:` or `text:` item is part of: the `doc:` item of the same document.
CREATE TRIGGER search_article_insert AFTER INSERT ON item
WHEN new.item_type = 'reading' AND (new.remote_key LIKE 'doc:%' OR new.remote_key LIKE 'text:%') BEGIN
    DELETE FROM search_doc WHERE kind = 'article' AND ref = (SELECT id FROM item WHERE source_id = new.source_id
                                                             AND remote_key = 'doc:' || substr(new.remote_key, instr(new.remote_key, ':') + 1));
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_article WHERE ref = (SELECT id FROM item
        WHERE source_id = new.source_id AND remote_key = 'doc:' || substr(new.remote_key, instr(new.remote_key, ':') + 1));
END;
-- Only a change to what's searched rewrites it: opening a document or reading progress changes `doc:`'s data too, and
-- would make it "the most recently changed" (the ranking's tie-break) for nothing.
CREATE TRIGGER search_article_update AFTER UPDATE OF title, data_json ON item
WHEN new.item_type = 'reading' AND (
    (new.remote_key LIKE 'doc:%' AND (old.title IS NOT new.title
        OR json_extract(old.data_json, '$.author') IS NOT json_extract(new.data_json, '$.author')
        OR json_extract(old.data_json, '$.site_name') IS NOT json_extract(new.data_json, '$.site_name')))
    OR (new.remote_key LIKE 'text:%' AND old.data_json IS NOT new.data_json)) BEGIN
    DELETE FROM search_doc WHERE kind = 'article' AND ref = (SELECT id FROM item WHERE source_id = new.source_id
                                                             AND remote_key = 'doc:' || substr(new.remote_key, instr(new.remote_key, ':') + 1));
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_article WHERE ref = (SELECT id FROM item
        WHERE source_id = new.source_id AND remote_key = 'doc:' || substr(new.remote_key, instr(new.remote_key, ':') + 1));
END;
-- The `doc:` item gone: its article goes. The `text:` item gone (archived): the article stays, details only.
CREATE TRIGGER search_article_delete AFTER DELETE ON item
WHEN old.item_type = 'reading' AND (old.remote_key LIKE 'doc:%' OR old.remote_key LIKE 'text:%') BEGIN
    DELETE FROM search_doc WHERE kind = 'article' AND ref IN (old.id, (SELECT id FROM item WHERE source_id = old.source_id
                                                             AND remote_key = 'doc:' || substr(old.remote_key, instr(old.remote_key, ':') + 1)));
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_article WHERE ref = (SELECT id FROM item
        WHERE source_id = old.source_id AND remote_key = 'doc:' || substr(old.remote_key, instr(old.remote_key, ':') + 1));
END;

CREATE TRIGGER search_highlight_insert AFTER INSERT ON item WHEN new.item_type = 'reading' AND new.remote_key LIKE 'hl:%' BEGIN
    DELETE FROM search_doc WHERE kind = 'highlight' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_highlight WHERE ref = new.id;
END;
CREATE TRIGGER search_highlight_update AFTER UPDATE OF data_json ON item WHEN new.item_type = 'reading' AND new.remote_key LIKE 'hl:%'
    AND (json_extract(old.data_json, '$.content') IS NOT json_extract(new.data_json, '$.content')
         OR json_extract(old.data_json, '$.notes') IS NOT json_extract(new.data_json, '$.notes')) BEGIN
    DELETE FROM search_doc WHERE kind = 'highlight' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_highlight WHERE ref = new.id;
END;
CREATE TRIGGER search_highlight_delete AFTER DELETE ON item WHEN old.item_type = 'reading' AND old.remote_key LIKE 'hl:%' BEGIN
    DELETE FROM search_doc WHERE kind = 'highlight' AND ref = old.id;
END;

INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_article;
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_highlight;
