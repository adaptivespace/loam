-- Systemwide search (ADR 0017 "One full-text index"): one SQLite FTS5 index over what loam
-- holds. `search_doc` is one row per thing found, `ref` the source row's own id (a goal's, a comment's, a contact's), its
-- `title` and `body` the text searched; `search_fts` indexes them (external content: the text is stored once, in
-- search_doc). AUTOINCREMENT: a document's id is never handed out again (docs/DESIGN.md); a changed source gets a new one.
--
-- Each kind's document is defined once, by a view `search_<kind>` (kind, ref, title, body): the triggers below, this
-- backfill and loam.search.rebuild (the daily purge's safety net, and `loam restore`) all read it. The triggers keep
-- the index current in the transaction of every write, whichever path makes it (a route, a sync, a cascade, a purge).
-- staff-engineer: a migration that rebuilds a source table (CREATE x_new, INSERT, DROP x, RENAME) fails while the views
-- read it ("error in view search_contact: no such table"), and DROP x takes x's triggers with it. So: keep the SQL of
-- every search_% view and trigger (sqlite_master), drop them, rebuild the table, then create them again, views first
-- (tests/test_search_index.py does exactly that, and checks every trigger is there). The views and triggers use nothing newer than SQLite 3.40
-- (no concat_ws, no ORDER BY in an aggregate): the backup and restore scripts check a copy with the host's sqlite3.

CREATE TABLE search_doc (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    kind   TEXT NOT NULL,                     -- goal | comment | contact
    ref    NOT NULL,                          -- the source row's id, as it stores it
    title  TEXT NOT NULL,
    body   TEXT NOT NULL,
    UNIQUE (kind, ref)
);
-- prefix = '2': a two-letter prefix (what the palette asks after two keystrokes) has an index of its own; merging every
-- word that starts with "th" took five times as long.
CREATE VIRTUAL TABLE search_fts USING fts5 (title, body, content = 'search_doc', content_rowid = 'id',
                                            tokenize = 'unicode61 remove_diacritics 2', prefix = '2');
CREATE TRIGGER search_doc_insert AFTER INSERT ON search_doc BEGIN
    INSERT INTO search_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;
CREATE TRIGGER search_doc_delete AFTER DELETE ON search_doc BEGIN
    INSERT INTO search_fts (search_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
END;
CREATE TRIGGER search_doc_update AFTER UPDATE ON search_doc BEGIN
    INSERT INTO search_fts (search_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
    INSERT INTO search_fts (rowid, title, body) VALUES (new.id, new.title, new.body);
END;

-- Goals: the title and the notes. Every live row, a recurring series' segments too (a hit is shown as the series'
-- current occurrence). A deleted goal leaves; restored, it's back.
CREATE VIEW search_goal AS
    SELECT 'goal' AS kind, id AS ref, title, coalesce(notes_md, '') AS body FROM goal WHERE deleted_at IS NULL;
-- Comments: their text. Found under their goal, while it lives (loam.search).
CREATE VIEW search_comment AS
    SELECT 'comment' AS kind, id AS ref, '' AS title, body_md AS body FROM comment;
-- Contacts: the name, then the details, the context and every history entry.
CREATE VIEW search_contact AS
    SELECT 'contact' AS kind, c.id AS ref, c.name AS title,
           coalesce(c.company || char(10), '') || coalesce(c.role || char(10), '') || coalesce(c.email || char(10), '')
           || coalesce(c.phone || char(10), '') || c.context_md || char(10)
           || coalesce((SELECT group_concat(text, char(10)) FROM (SELECT text FROM contact_entry WHERE contact_id = c.id ORDER BY day, id)), '')
           AS body
    FROM contact c;

CREATE TRIGGER search_goal_insert AFTER INSERT ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_goal WHERE ref = new.id;
END;
CREATE TRIGGER search_goal_update AFTER UPDATE OF title, notes_md, deleted_at ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_goal WHERE ref = new.id;
END;
CREATE TRIGGER search_goal_delete AFTER DELETE ON goal BEGIN
    DELETE FROM search_doc WHERE kind = 'goal' AND ref = old.id;
END;

CREATE TRIGGER search_comment_insert AFTER INSERT ON comment BEGIN
    DELETE FROM search_doc WHERE kind = 'comment' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_comment WHERE ref = new.id;
END;
CREATE TRIGGER search_comment_update AFTER UPDATE OF body_md ON comment BEGIN
    DELETE FROM search_doc WHERE kind = 'comment' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_comment WHERE ref = new.id;
END;
CREATE TRIGGER search_comment_delete AFTER DELETE ON comment BEGIN
    DELETE FROM search_doc WHERE kind = 'comment' AND ref = old.id;
END;

CREATE TRIGGER search_contact_insert AFTER INSERT ON contact BEGIN
    DELETE FROM search_doc WHERE kind = 'contact' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact WHERE ref = new.id;
END;
CREATE TRIGGER search_contact_update AFTER UPDATE OF name, email, phone, company, role, context_md ON contact BEGIN
    DELETE FROM search_doc WHERE kind = 'contact' AND ref = new.id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact WHERE ref = new.id;
END;
CREATE TRIGGER search_contact_delete AFTER DELETE ON contact BEGIN
    DELETE FROM search_doc WHERE kind = 'contact' AND ref = old.id;
END;
-- A history entry is part of its contact's document. Deleting the contact deletes its entries (ON DELETE CASCADE),
-- whose triggers then find no contact to index.
CREATE TRIGGER search_contact_entry_insert AFTER INSERT ON contact_entry BEGIN
    DELETE FROM search_doc WHERE kind = 'contact' AND ref = new.contact_id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact WHERE ref = new.contact_id;
END;
CREATE TRIGGER search_contact_entry_update AFTER UPDATE OF text, day, contact_id ON contact_entry BEGIN  -- day: the order
    DELETE FROM search_doc WHERE kind = 'contact' AND ref IN (old.contact_id, new.contact_id);
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact WHERE ref IN (old.contact_id, new.contact_id);
END;
CREATE TRIGGER search_contact_entry_delete AFTER DELETE ON contact_entry BEGIN
    DELETE FROM search_doc WHERE kind = 'contact' AND ref = old.contact_id;
    INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact WHERE ref = old.contact_id;
END;

-- An existing database's documents.
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_goal;
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_comment;
INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM search_contact;
