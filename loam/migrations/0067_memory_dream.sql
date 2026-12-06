-- Memory, Phase 3: a nightly dream. Once a night, at or after Settings → Sources → Memory's Nightly dream
-- (honcho.HonchoConfig.dream_at, loam's timezone), the dream job (loam.memory.dream) asks Honcho to consolidate the
-- shared view (`owner` observing itself), or decides not to. Each night's outcome is a row here: that's what makes it
-- once a night across restarts, and `scheduled` rows date the "since the last dream" a night counts new conclusions
-- from. AUTOINCREMENT: never reused (docs/DESIGN.md).
CREATE TABLE memory_dream (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,                     -- when loam asked Honcho, or decided not to
    outcome  TEXT NOT NULL CHECK (outcome IN ('scheduled', 'nothing_new', 'refused'))
);
