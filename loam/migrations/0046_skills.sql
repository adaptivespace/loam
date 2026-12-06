-- Skills (ADR 0022): your skill library, owner-only. A skill is a name; each import that changes it is a
-- new version, never changed again (no UPDATE); a version's files point at their bytes by sha256, so versions share the
-- files they have in common, and `loam backup` carries them with the rest. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE skill (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,         -- ^[a-z0-9]+(-[a-z0-9]+)*$, 1-64 characters (loam.skills.NAME)
    created_at  TEXT NOT NULL
);
CREATE TABLE skill_version (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id       INTEGER NOT NULL REFERENCES skill (id) ON DELETE CASCADE,
    version        INTEGER NOT NULL,           -- 1, 2, … per skill
    description    TEXT NOT NULL,              -- SKILL.md's, 1-1024 characters
    size           INTEGER NOT NULL,           -- bytes, all its files
    file_count     INTEGER NOT NULL,
    has_scripts    INTEGER NOT NULL CHECK (has_scripts IN (0, 1)),
    warnings_json  TEXT NOT NULL DEFAULT '[]', -- what the import warned about, values masked
    created_at     TEXT NOT NULL,
    UNIQUE (skill_id, version)
);
CREATE TABLE skill_blob (
    sha256   TEXT PRIMARY KEY,
    content  BLOB NOT NULL
);
CREATE TABLE skill_file (
    version_id  INTEGER NOT NULL REFERENCES skill_version (id) ON DELETE CASCADE,
    path        TEXT NOT NULL,                 -- relative, NFC, '/'-separated, checked on import
    size        INTEGER NOT NULL,
    sha256      TEXT NOT NULL REFERENCES skill_blob (sha256),
    PRIMARY KEY (version_id, path)
) WITHOUT ROWID;
CREATE INDEX skill_file_blob ON skill_file (sha256);
