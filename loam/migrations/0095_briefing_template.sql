-- Named templates of the daily briefing (ADR 0044): "Weekday morning", "Weekend", each with its own versions
-- (briefing_config), its own recurring task (`task_id`, the series' root goal; NULL while it has none, as owner.desk_task_id)
-- and so its own days, time and agent. Ids are AUTOINCREMENT: never reused (docs/DESIGN.md). Deleted in Settings, a template is
-- archived (`archived_at`), never removed: its versions, briefings and trials keep pointing at it, and its id stays its own.
-- A name is a live template's alone (case aside, as SQLite's NOCASE folds ASCII; loam.briefing_config checks the rest).
CREATE TABLE briefing_template (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    task_id      TEXT,
    created_at   TEXT NOT NULL,
    archived_at  TEXT
);
CREATE UNIQUE INDEX briefing_template_name ON briefing_template (name COLLATE NOCASE) WHERE archived_at IS NULL;

-- The template each version is of, each kept briefing was written with, and each trial tried for.
ALTER TABLE briefing_config ADD COLUMN template_id INTEGER REFERENCES briefing_template (id);
ALTER TABLE briefing ADD COLUMN template_id INTEGER REFERENCES briefing_template (id);
ALTER TABLE briefing_trial ADD COLUMN template_id INTEGER;  -- no foreign key, as the rest of a trial's

-- Today's one configuration is the first template, with every version it has, every briefing and trial kept, and its
-- Daily briefing task: the oldest live recurring one assigned to an agent, as loam.briefing.task_series found it.
-- Nothing is made again and no id moves; the columns are new, so no version's configuration is edited. On a fresh
-- database it's made here all the same, before briefing_config.ensure saves its version 1.
INSERT INTO briefing_template (name, task_id, created_at)
    SELECT 'Daily briefing',
           (SELECT id FROM goal WHERE title = 'Daily briefing' AND assignee_id IS NOT NULL AND recur_freq IS NOT NULL
               AND series_root_id IS NULL AND deleted_at IS NULL ORDER BY created_at LIMIT 1),
           coalesce((SELECT min(created_at) FROM briefing_config), strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
UPDATE briefing_config SET template_id = (SELECT min(id) FROM briefing_template);
UPDATE briefing SET template_id = (SELECT min(id) FROM briefing_template);
UPDATE briefing_trial SET template_id = (SELECT min(id) FROM briefing_template);
