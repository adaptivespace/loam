-- The Desk editor and the edition time (ADR 0040): your pick, on your row as your chief of staff is (ADR 0039),
-- so restoring an agent's version can't move it. NULL: none picked (a deleted agent counts as none), and no pages are
-- built. desk_at: "New pages at", HH:MM in loam's timezone. desk_task_id: the recurring task "Desk" loam keeps in
-- step with both (its series' root goal), NULL while there's none.
ALTER TABLE owner ADD COLUMN desk_editor_id INTEGER REFERENCES agent (id);
ALTER TABLE owner ADD COLUMN desk_at TEXT NOT NULL DEFAULT '07:00';
ALTER TABLE owner ADD COLUMN desk_task_id TEXT;
