-- The Reader's inbox (ADR 0027): a mailbox whose every mail becomes a document in loam's library, then is deleted.
-- Its settings are its integration's (kind reader-inbox); these keep what a run needs besides.
--
-- `reader_inbox`: which mailbox the owner is asked about (`mailbox`: its user, host and folder as a JSON array), how
-- many mails it held when last counted and when (`counted_at`: only after loam opened it; until then there's nothing
-- to confirm), and whether the owner confirmed that they may be imported and deleted. A new mailbox has no
-- confirmation: a row for another mailbox counts for nothing. `waiting`: the last run stored nothing while Readwise's
-- library is the Reader's, so the log says so once. `held`: without UIDPLUS, what holds back the expunge.
CREATE TABLE reader_inbox (
    integration_id  INTEGER PRIMARY KEY REFERENCES integration(id) ON DELETE CASCADE,
    mailbox         TEXT NOT NULL,
    counted         INTEGER NOT NULL DEFAULT 0,
    counted_at      TEXT,
    confirmed_at    TEXT,
    waiting         INTEGER NOT NULL DEFAULT 0 CHECK (waiting IN (0, 1)),
    held            TEXT,
    at              TEXT NOT NULL
);

-- The mails that couldn't become documents: they stay in the mailbox, listed with why (`uid`: UIDVALIDITY:UID). A row
-- goes when its mail leaves the folder or makes a document; at most loam.reader_inbox.FAILED_KEEP rows are kept.
CREATE TABLE reader_inbox_failed (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration(id) ON DELETE CASCADE,
    uid             TEXT NOT NULL,
    subject         TEXT,
    sender          TEXT,
    reason          TEXT NOT NULL,
    at              TEXT NOT NULL,
    UNIQUE (integration_id, uid)
);

-- A library document's mail (loam.integrations.library: `message_id`), so a mail seen again makes no second document.
CREATE INDEX item_message_id ON item (json_extract(data_json, '$.message_id')) WHERE json_extract(data_json, '$.message_id') IS NOT NULL;
