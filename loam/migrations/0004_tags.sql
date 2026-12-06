-- Tags on goals. Name-sourced tags are recomputed from the title on every title change;
-- explicit tags live only here and are never written into the title.

CREATE TABLE goal_tag (
    goal_id   TEXT NOT NULL,
    tag_id    INTEGER NOT NULL,
    source    TEXT NOT NULL CHECK (source IN ('name', 'explicit')),
    spelling  TEXT NOT NULL,   -- as written on this goal; the tag's display is the most common spelling
    PRIMARY KEY (goal_id, tag_id)
) WITHOUT ROWID;

CREATE INDEX goal_tag_tag ON goal_tag (tag_id);

-- The default pinned tags from setup get their badges (a palette separate from the 6 goal colors).
UPDATE tag SET badge = 'indigo' WHERE key = 'work' AND badge IS NULL;
UPDATE tag SET badge = 'teal' WHERE key = 'personal' AND badge IS NULL;
