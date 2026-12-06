-- A contact's former id, never a contact's again (ADR 0065 §1). A merge (PR 3b) leaves the
-- merged-away contact's id here, pointing at the contact kept (`contact_id`), with the name and email the kept contact
-- didn't take, which `match` also reads. Deleting a contact leaves its own id here with nothing else: a tombstone. It
-- clears the name and email of every alias that pointed at the contact first, inside the same write, since the foreign
-- key then nulls their `contact_id` and nothing tells which were its. An alias never points at another (one hop).
CREATE TABLE contact_alias (
    id          TEXT PRIMARY KEY,                                     -- the former contact's ULID
    contact_id  TEXT REFERENCES contact (id) ON DELETE SET NULL,      -- the contact it is now; NULL: deleted
    name        TEXT,                                                 -- a merge's: the name the kept contact didn't take
    email       TEXT,                                                 -- a merge's: the email the kept contact didn't take
    merge_id    INTEGER,                                              -- the merge that made it (PR 3b's contact_merge, kept for good); NULL: a tombstone
    CHECK (merge_id IS NOT NULL OR (contact_id IS NULL AND name IS NULL AND email IS NULL))  -- a tombstone keeps nothing but the id
);
CREATE INDEX contact_alias_contact ON contact_alias (contact_id);
-- Whatever path writes a contact (a create, a moment, a settled decision), an id that was one never is again. A trigger
-- goes with its table: a migration that rebuilds `contact` must create this one again (tests/test_ids.py fails without it).
CREATE TRIGGER contact_id_never_reused BEFORE INSERT ON contact WHEN EXISTS (SELECT 1 FROM contact_alias WHERE id = NEW.id)
BEGIN
    SELECT RAISE(ABORT, 'contact id merged or deleted: never a contact''s again');
END;
