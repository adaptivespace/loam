-- Your contact decisions feed memory (ADR 0065 §5): each one that teaches something, settled while memory
-- and Send my words are on, is one conclusion of the shared view, worded by loam (loam.contact_memory), which the
-- memory job posts into Honcho's `contact-decisions` session. Kept for good as the audit of what loam wrote as yours
-- and why (`ref`, `contact_ids`, by ids); the text only until Honcho has it, as a memory's. Removed (undoing the merge,
-- deleting a contact it names): one still waiting is never posted, a posted one is deleted by the job (`removed_at`).
CREATE TABLE memory_conclusion (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ref          TEXT NOT NULL UNIQUE,              -- contact-review:<id> or contact-merge:<id>: the decision it's of
    contact_ids  TEXT NOT NULL,                     -- JSON: every contact id the decision named
    text         TEXT,                              -- the conclusion, until Honcho has it or it's removed
    made_at      TEXT NOT NULL,
    honcho_id    TEXT,                              -- Honcho's conclusion id, once posted
    posted_at    TEXT,
    remove       INTEGER NOT NULL DEFAULT 0 CHECK (remove IN (0, 1)),  -- marked: never posted, or deleted from Honcho
    removed_at   TEXT,                              -- gone: never posted, or deleted (a 404 counted as gone)
    CHECK ((honcho_id IS NULL) = (posted_at IS NULL)),
    CHECK (removed_at IS NULL OR remove = 1)
);
CREATE INDEX memory_conclusion_waiting ON memory_conclusion (id) WHERE honcho_id IS NULL AND remove = 0;
CREATE INDEX memory_conclusion_removing ON memory_conclusion (id) WHERE remove = 1 AND removed_at IS NULL;
