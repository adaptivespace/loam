-- Memory, Phase 1 (ADR 0032): your words that reach agents (your message to one, your comment on a goal one
-- follows) go to Honcho as your messages, in a session each, for Honcho's deriver to conclude from. One row per message,
-- once however many agents or accounts it reached (`ref`), waiting here with its text until the memory job posts it
-- (loam.memory.work); then the text goes and Honcho's id comes. A session is restricted while any message in it is
-- (from a private source, or a comment on a goal restricted material names); a conclusion is restricted
-- unless every message it cites is loam's, posted, in a session that isn't (loam.memory.clear_words). Rows aren't
-- deleted once posted: they're how a conclusion's citations are judged. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE memory_message (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ref         TEXT NOT NULL UNIQUE,                 -- what it is in loam, once: comment:<id>, message:<channel>:<its own id>
    session     TEXT NOT NULL,                        -- Honcho's session: goal-<goal id>, conversation-<hash of account and conversation>
    honcho_id   TEXT UNIQUE,                          -- Honcho's message id; NULL while it waits
    source      TEXT NOT NULL CHECK (source IN ('message', 'comment')),
    message_id  INTEGER,                              -- message: the item it arrived as
    comment_id  TEXT,                                 -- comment: yours
    goal_id     TEXT,                                 -- comment: the goal it's on
    restricted  INTEGER NOT NULL CHECK (restricted IN (0, 1)),
    derived     INTEGER NOT NULL DEFAULT 0 CHECK (derived IN (0, 1)),  -- a conclusion of the shared view cited it
    created_at  TEXT NOT NULL,                        -- when you wrote it (a mail's Date, a comment's time), as Honcho is told
    kept_at     TEXT NOT NULL,                        -- when loam kept it: the purge and the deriver's silence count from it
    text        TEXT                                  -- only while it waits
);
CREATE INDEX memory_message_waiting ON memory_message (id) WHERE honcho_id IS NULL;
CREATE INDEX memory_message_session ON memory_message (session) WHERE restricted = 1;
CREATE INDEX memory_message_derived ON memory_message (id) WHERE derived = 1;
