-- The Desk (ADR 0040): standing beats, a front page per beat. Every id here is AUTOINCREMENT and every code is
-- kept for good (desk_code), so nothing is ever handed out twice (docs/DESIGN.md).

-- A beat: its code and name as shown, the brief in plain sentences (JSON: follows, starts_from {vault_id, path},
-- more_like[], leave_out[], cadence daily | weekly | when-it-matters), where each line came from (provenance), and the
-- sources the editor reads (feed ids, sender addresses, query strings), never shown to you (no owner route returns them).
-- Deleted is a mark: its editions stay, and so does its code's row.
CREATE TABLE desk_beat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    brief_json TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '{}',
    provenance_json TEXT NOT NULL DEFAULT '{}',
    check_in_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused')),
    created_at TEXT NOT NULL,
    deleted_at TEXT
);

-- Every code ever used, once: renamed away or deleted, it's retired (retired_at) and never comes back.
CREATE TABLE desk_code (
    code TEXT PRIMARY KEY,
    beat_id INTEGER NOT NULL REFERENCES desk_beat (id),
    created_at TEXT NOT NULL,
    retired_at TEXT
);

-- An edition: one beat's front page for a date, as an agent published it. Never changed after.
CREATE TABLE desk_edition (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    beat_id INTEGER NOT NULL REFERENCES desk_beat (id),
    date TEXT NOT NULL,
    is_first INTEGER NOT NULL,
    quiet INTEGER NOT NULL,
    items_read INTEGER NOT NULL,
    left_out INTEGER NOT NULL,
    agent_id INTEGER NOT NULL,
    run_id INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE (beat_id, date)
);

-- A story on an edition's page, in its slot and order. Each points to a library document (document_id) or a vault note
-- (note_vault_id, note_path). Its title (the library's or the note's), source and link are loam's, copied when it was
-- published, so the page stays as it was when the document goes; its headline is the editor's wording, or the title.
-- excerpt and quote are verbatim; headline, why, new_to_notes, reason and label are the agent's.
CREATE TABLE desk_story (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    edition_id INTEGER NOT NULL REFERENCES desk_edition (id),
    slot TEXT NOT NULL CHECK (slot IN ('lead', 'second', 'rail', 'under', 'left_out')),
    position INTEGER NOT NULL,
    rail_kind TEXT CHECK (rail_kind IN ('tangential', 'archive', 'from-notes', 'from-chat', 'also-today')),
    document_id TEXT,
    note_vault_id INTEGER,
    note_path TEXT,
    headline TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    url TEXT,
    minutes INTEGER,
    place TEXT,
    excerpt TEXT,
    why TEXT,
    reason TEXT,
    label TEXT,
    new_to_notes TEXT,
    quote TEXT,
    quote_vault_id INTEGER,
    quote_path TEXT,
    quote_title TEXT,
    CHECK ((document_id IS NULL) <> (note_path IS NULL))
);
CREATE INDEX desk_story_edition ON desk_story (edition_id, slot, position);
CREATE INDEX desk_story_document ON desk_story (document_id);
