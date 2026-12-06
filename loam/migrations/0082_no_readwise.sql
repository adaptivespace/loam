-- Readwise is gone from loam: the sync, its highlight outbox (0031, 0051, 0052, 0066's favorited_at) and the
-- one-off import and detach. What they brought stays as it is: every document, text, highlight, note, favorite, review
-- and share link is an item of the library (ADR 0025) or keyed by one, and reading_origin keeps Readwise's keys
-- (`readwise-v2`) as the record of what came from where. No id changes, and none is given out again.
--
-- The outbox is empty on an instance that detached: only a `readwise` integration's highlights went through it,
-- and the detach refused while anything waited, then emptied it. So an instance with a `readwise` integration that
-- still holds anything (its library not detached: items, goal links, the import's keys and listings, a feed's ledger)
-- or with anything in the outbox stops here, before a thing is changed: this loam can't send those changes, nor read
-- that library as the Reader's. Run the loam before this one, detach (its documented step there), then deploy again. A
-- `readwise` integration with nothing left (an importer whose library was merged, or one never synced) goes, with its
-- log, its source and its outbox's wait.
CREATE TEMP TABLE readwise_left (n INTEGER NOT NULL
    CONSTRAINT "a Readwise library or highlight outbox still holds something: detach it with the loam before #498 first" CHECK (n = 0));
INSERT INTO readwise_left (n) SELECT
    (SELECT COUNT(*) FROM item i JOIN integration_source s ON s.id = i.source_id JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'readwise')
  + (SELECT COUNT(*) FROM item_goal_link l JOIN integration_source s ON s.id = l.source_id JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'readwise')
  + (SELECT COUNT(*) FROM reading_origin o JOIN integration_source s ON s.id = o.source_id JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'readwise')
  + (SELECT COUNT(*) FROM reading_listing l JOIN integration_source s ON s.id = l.source_id JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'readwise')
  + (SELECT COUNT(*) FROM reader_feed_entry e JOIN integration_source s ON s.id = e.source_id JOIN integration g ON g.id = s.integration_id WHERE g.kind = 'readwise')
  + (SELECT COUNT(*) FROM reading_outbox);
DROP TABLE readwise_left;

-- Foreign keys are off while this runs and checked before it commits (db.migrate): whatever else still pointed at such
-- an integration stops the migration rather than going with it.
DELETE FROM integration_log WHERE integration_id IN (SELECT id FROM integration WHERE kind = 'readwise');
DELETE FROM reading_outbox_wait WHERE integration_id IN (SELECT id FROM integration WHERE kind = 'readwise');
DELETE FROM integration_source WHERE integration_id IN (SELECT id FROM integration WHERE kind = 'readwise');
DELETE FROM integration WHERE kind = 'readwise';

-- reading_outbox and reading_outbox_wait stay, empty: nothing in this loam reads them, but the loam before it does at
-- every start and tick (reading_outbox.purge, due), so `scripts/rollback.sh` to it keeps working. A later migration
-- drops them once rolling back past an earlier issue no longer matters.
