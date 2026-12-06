-- A chat anchored to a passage of a note (ADR 0046): you selected text in a note and asked an agent about it in the
-- panel beside the note. The anchor is which note, the passage's text, its range in the whole file ([range_from,
-- range_to) in UTF-16 code units, frontmatter included) and the note's version (its blob sha) it is a range of. It never
-- changes but by an applied change (loam.passage.apply), which moves it to the new version, range and text. No foreign
-- key to the vault: a deleted vault's ids are never reused, and a run whose agent can't read the note now isn't given the
-- passage (loam.passage.prompt).
CREATE TABLE chat_anchor (
    conversation_id  TEXT PRIMARY KEY REFERENCES conversation (id) ON DELETE CASCADE,
    vault_id         INTEGER NOT NULL,  -- the vault's integration id
    path             TEXT NOT NULL,     -- the note's path in the vault, as git spells it
    range_from       INTEGER NOT NULL CHECK (range_from >= 0),
    range_to         INTEGER NOT NULL CHECK (range_to >= range_from),
    passage          TEXT NOT NULL,     -- the text in that range at that version: a range is never trusted alone
    etag             TEXT NOT NULL      -- the note's blob sha the range is of
) WITHOUT ROWID;

-- A turn's proposed change to its conversation's passage (propose_change, from its own run only): the replacement text,
-- the anchor's version it was made for, and when you applied it (null until then). Never a write by the agent.
ALTER TABLE chat_message ADD COLUMN proposal TEXT;
ALTER TABLE chat_message ADD COLUMN proposal_etag TEXT;
ALTER TABLE chat_message ADD COLUMN proposal_applied_at TEXT;
