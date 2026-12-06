-- Rules that mark mail and calendar events #private (ADR 0066's amendment; loam.private_rules).
--
-- Mail and events carry no tag of their own, so you mark them by rule:
-- - `mail`: every message in one folder, label or channel of an account (`source_id`, the account's resource) is
--   #private, and so is the same message (its Message-ID) wherever else loam has it: a Gmail label is a folder over IMAP,
--   and the same message sits in the inbox too;
-- - `event`: every event in one calendar (`source_id`), every event whose title holds a keyword (`keyword`, any case),
--   or both: that calendar's events with the keyword.
-- A #private item is `private`, whatever its source's level: hidden from every run below `private`. Matched as it's read,
-- never stored on the item, so a rule counts from the moment it's added, and nothing a sync forgets fails open.
--
-- A rule goes with its account's or calendar's integration (ON DELETE CASCADE; a source loam stops seeing stays, as its
-- items do). Ids are never reused (AUTOINCREMENT).

CREATE TABLE private_rule (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('mail', 'event')),
    source_id   INTEGER REFERENCES integration_source (id) ON DELETE CASCADE,  -- NULL: every calendar (an event rule)
    keyword     TEXT CHECK (keyword IS NULL OR length(trim(keyword)) BETWEEN 1 AND 100),  -- an event rule's, in the title
    created_at  TEXT NOT NULL,
    CHECK (kind = 'event' OR (source_id IS NOT NULL AND keyword IS NULL)),  -- a mail rule is its folder alone
    CHECK (source_id IS NOT NULL OR keyword IS NOT NULL)  -- a rule matches something less than everything
);
