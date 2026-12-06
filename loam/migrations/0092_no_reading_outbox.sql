-- Readwise's highlight outbox goes. Migration 82 emptied it and kept its two tables for a rollback to the
-- release before it, which reads them at every start and tick. A release without the Readwise outbox is `loam:previous` now, so no
-- rollback reaches that release and nothing reads them. Dropping a table drops its indexes and its sqlite_sequence row;
-- no table points at either one. The ids it handed out stay unused: the table is gone with them.
--
-- Both tables are empty since 82, and nothing in loam writes them. If a row is there all the same, the migration stops
-- before a thing is changed (a named CHECK), rather than lose it.
CREATE TEMP TABLE reading_outbox_left (n INTEGER NOT NULL
    CONSTRAINT "the Readwise highlight outbox holds a row: nothing in loam can send it, so look at it before this migration drops it" CHECK (n = 0));
INSERT INTO reading_outbox_left (n) SELECT (SELECT COUNT(*) FROM reading_outbox) + (SELECT COUNT(*) FROM reading_outbox_wait);
DROP TABLE reading_outbox_left;

DROP TABLE reading_outbox;
DROP TABLE reading_outbox_wait;
