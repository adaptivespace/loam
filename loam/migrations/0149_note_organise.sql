-- Organising the notes you have into the wiki (#94, ADR 0019's amendment 2026-12-18 "Organise my notes"): the curator
-- proposes a folder for each of your notes, you decide, and loam moves them in one commit.

-- One ask of the curator, for one notes base kept in loam: the agent asked (only it answers), the one-off task that asks
-- it, and, once you organised, the commit that did. What it moved is in that commit's message (loam.integrations.vault
-- `moved`), so Put back and each note's dates read it from git alone. AUTOINCREMENT: an id is never handed out again.
CREATE TABLE note_organise (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    vault_id      INTEGER NOT NULL,
    agent_id      INTEGER NOT NULL,
    goal_id       TEXT,                          -- the curator's task
    asked_at      TEXT NOT NULL,
    commit_sha    TEXT,                          -- Organise my notes' commit
    organised_at  TEXT,
    back_sha      TEXT,                          -- Put them back's commit
    back_at       TEXT
);
CREATE INDEX note_organise_vault ON note_organise (vault_id);

-- Each note offered to the curator, by its path and its blob then; `folder` and `summary` are its proposal (NULL: not
-- placed yet), and `blob` then the version it proposed for. The proposal is ready once every note still there has one.
CREATE TABLE note_organise_place (
    organise_id  INTEGER NOT NULL REFERENCES note_organise (id) ON DELETE CASCADE,
    path         TEXT NOT NULL,
    blob         TEXT NOT NULL,
    folder       TEXT CHECK (folder IN ('Concepts', 'People', 'Sources', 'Journal', 'Notes')),
    summary      TEXT,
    PRIMARY KEY (organise_id, path)
);

-- A note a write moved (organising, putting back), recorded in note_log from its old path and blob to its new ones, so
-- loam.ingest `_dealt` follows it: a move isn't new material. NULL: the row's path is the one it had.
ALTER TABLE note_log ADD COLUMN path_before TEXT;
