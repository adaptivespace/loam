-- Readwise highlights, saved in loam at once and sent in the background (ADR 0014). One entry per
-- highlight change waiting for Readwise: later changes to the same highlight fold into it. Once Readwise has it, the
-- entry goes and the highlight is an item like any synced one. Ids are AUTOINCREMENT: never reused (docs/DESIGN.md).

CREATE TABLE reading_outbox (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,                 -- also the order the outbox is worked in
    source_id     INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    document_id   TEXT NOT NULL,                                     -- Readwise's id of the document
    highlight_id  TEXT,                                              -- Readwise's id; NULL for a create until it's made
    action        TEXT NOT NULL CHECK (action IN ('create', 'update', 'delete')),
    content       TEXT,                                              -- a create's passage, as sent
    notes         TEXT,                                              -- a create's or an update's note
    state         TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'failed')),
    error         TEXT,                                              -- why it failed, or why the last try didn't go
    sent_at       TEXT,                                              -- a create's first send: from then on it may be there
    created_at    TEXT NOT NULL,
    CHECK ((action = 'create') = (content IS NOT NULL)),
    CHECK (action = 'create' OR highlight_id IS NOT NULL)
);
CREATE INDEX reading_outbox_source ON reading_outbox (source_id, state, id);
CREATE INDEX reading_outbox_document ON reading_outbox (document_id);
CREATE UNIQUE INDEX reading_outbox_highlight ON reading_outbox (highlight_id) WHERE highlight_id IS NOT NULL;  -- one each

-- The outbox's wait, per integration: Readwise's rate limit is per token, so one 429 holds every entry, and folding,
-- retrying or discarding an entry can't cut it short. `failures`: tries in a row Readwise couldn't take (0: none).
CREATE TABLE reading_outbox_wait (
    integration_id  INTEGER NOT NULL UNIQUE REFERENCES integration (id) ON DELETE CASCADE,
    not_before      TEXT,
    failures        INTEGER NOT NULL DEFAULT 0
);
