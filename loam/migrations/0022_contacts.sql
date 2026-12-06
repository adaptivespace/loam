-- Contacts: people, their contact details, the context of the relationship and a history, tagged with the
-- planner's own tags. loam is the store and starts empty (no import of the Markdown CRM: ADR 0008). Ids are ULIDs,
-- authors principal ids (docs/DESIGN.md).

CREATE TABLE contact (
    id              TEXT PRIMARY KEY,            -- ULID
    name            TEXT NOT NULL,
    email           TEXT,
    phone           TEXT,
    company         TEXT,
    role            TEXT,
    context_md      TEXT NOT NULL DEFAULT '',     -- how you know each other, what matters; anything else worth keeping
    created_at      TEXT NOT NULL,
    modified_at     TEXT NOT NULL,
    created_by_id   INTEGER NOT NULL,
    modified_by_id  INTEGER NOT NULL
);

-- The history: one entry per contact moment, a day and a short text. The newest day is the contact's last contact.
CREATE TABLE contact_entry (
    id          TEXT PRIMARY KEY,                -- ULID
    contact_id  TEXT NOT NULL REFERENCES contact (id) ON DELETE CASCADE,
    day         TEXT NOT NULL,                   -- YYYY-MM-DD
    text        TEXT NOT NULL,
    author_id   INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    edited_at   TEXT
);
CREATE INDEX contact_entry_contact ON contact_entry (contact_id, day);

-- The planner's tags (tag), on contacts too: a tag stays while a goal or a contact carries it (loam.tags).
CREATE TABLE contact_tag (
    contact_id  TEXT NOT NULL REFERENCES contact (id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tag (id),
    PRIMARY KEY (contact_id, tag_id)
) WITHOUT ROWID;
CREATE INDEX contact_tag_tag ON contact_tag (tag_id);

-- Contacts are other people's personal data: a scope of its own, off for every agent until you tick it. It needs
-- read, as calendar needs write. Versioned with the rest of the definition (loam/agents.py VERSIONED).
ALTER TABLE agent ADD COLUMN can_contacts INTEGER NOT NULL DEFAULT 0 CHECK (can_contacts IN (0, 1) AND (can_contacts = 0 OR can_read = 1));
