-- Contacts from notes: a contact moment an agent logs from a note, a meeting, a message or a goal keeps where it
-- came from. `source` is that pointer as canonical JSON (loam.contacts.MomentIn), a note's blob sha included: the version
-- that said it. `source_key` is the same without the version (loam.contacts.source_key): what makes the same moment
-- from a note read again one entry. Both NULL for an entry written by hand, as every entry before this. Columns added,
-- no table rebuilt: existing entries keep their ids and stay as they are.
ALTER TABLE contact_entry ADD COLUMN source TEXT;
ALTER TABLE contact_entry ADD COLUMN source_key TEXT;
-- The same (contact, source_key, text) is one entry: what contacts._land looks for, inside its write.
CREATE INDEX contact_entry_source ON contact_entry (contact_id, source_key) WHERE source_key IS NOT NULL;

-- A moment whose name could be more than one contact, that the agent left to you (`ask_owner`): the Contacts page's
-- "Needs you" list. You add it to one of the candidates, make a new contact of it, or ignore it; it's kept, settled,
-- with what you decided. AUTOINCREMENT: ids are never reused (docs/DESIGN.md).
CREATE TABLE contact_review (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    moment_json      TEXT NOT NULL,              -- the call as the agent made it: name, email, company, text, day, tag, source
    candidates_json  TEXT NOT NULL,              -- the contact ids it could be, as the 409 named them
    author_id        INTEGER NOT NULL,           -- the agent that asked
    created_at       TEXT NOT NULL,
    outcome          TEXT CHECK (outcome IN ('added', 'created', 'ignored')),  -- NULL while it waits for you
    contact_id       TEXT,                       -- added or created: the contact the moment landed on (no reference: it may be deleted later)
    settled_at       TEXT
);
CREATE INDEX contact_review_open ON contact_review (author_id) WHERE outcome IS NULL;
