-- Editing a highlight's passage.
--
-- On a Readwise library an edit is a delete and a create, kept as one change: Readwise can't change a passage. The
-- create's `replaces` is the Readwise id of the highlight it takes the place of, with that one's passage and offset
-- (`replaced_content`, `replaced_offset`): the page shows the create where that one was; Undo brings that one back while
-- its delete hasn't gone; and a create Readwise refuses after it went, discarded, makes the old passage again rather
-- than losing it. A create carries its highlight's tags (`tags_json`, a JSON list of names; Readwise's save takes them).
-- A delete now records when it's sent (`sent_at`), as a create does: from then on Readwise may have deleted it, and
-- nothing takes it back.
ALTER TABLE reading_outbox ADD COLUMN replaces TEXT;
ALTER TABLE reading_outbox ADD COLUMN replaced_content TEXT;
ALTER TABLE reading_outbox ADD COLUMN replaced_offset INTEGER;
ALTER TABLE reading_outbox ADD COLUMN tags_json TEXT;

-- A share link made at a highlight: which one, and the `#anchor` its path was given then (loam.share.anchor, from the
-- passage). In loam's own library an edit keeps the highlight's id, so the link's anchor follows the passage. NULL for
-- a link to the document, and for one made before this.
ALTER TABLE share_link ADD COLUMN highlight_id TEXT;
ALTER TABLE share_link ADD COLUMN anchor TEXT;
