-- Granola's meetings as files in the Meetings vault (ADR 0021): one row per meeting loam filed, what it last
-- wrote there, so a sync never overwrites what you changed. The meeting itself is its Granola item (loam's copy for
-- good); the file is the vault's. Pending: no row (or one for another vault), or a meeting or tag rules that changed
-- since, while the file is still `written` or `edited`. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE meeting_file (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id       INTEGER NOT NULL UNIQUE REFERENCES item (id) ON DELETE CASCADE,  -- the meeting
    vault_id      INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    path          TEXT NOT NULL,              -- where loam wrote it; a moved file is found by its granola_id
    content_hash  TEXT NOT NULL,              -- the meeting's item.content_hash it was filed from
    region_sha    TEXT NOT NULL,              -- sha256 of what loam last wrote between its markers
    -- refused: the vault refused its file (a symlink on its way, no free name); tried again when the meeting changes, or a day later
    state         TEXT NOT NULL CHECK (state IN ('written', 'edited', 'detached', 'removed', 'too_large', 'refused')),
    at            TEXT NOT NULL,              -- when loam last looked at the file
    tags_written  TEXT,                       -- the frontmatter's `tags:` line as loam last wrote it
    tags_own      INTEGER NOT NULL DEFAULT 0, -- 1: you changed that line; loam never writes it again
    rules_sha     TEXT                        -- sha256 of the tag rules and default tags last applied
);
CREATE INDEX meeting_file_vault ON meeting_file (vault_id);
