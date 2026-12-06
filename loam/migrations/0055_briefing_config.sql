-- The daily briefing's configuration (loam.briefing_config): what it reads and how it's laid out, yours to change
-- in loam. Each save is a new row (AUTOINCREMENT: ids never reused); the newest is the one in use. Version 1 is made at
-- start (briefing_config.ensure), today's briefing where the Daily briefing task exists, else the generic default.
CREATE TABLE briefing_config (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    config_json  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    created_by   INTEGER NOT NULL
);

-- The version each briefing was written with (NULL: before an earlier change).
ALTER TABLE briefing ADD COLUMN config_id INTEGER REFERENCES briefing_config (id);
