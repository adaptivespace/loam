-- Your chief of staff (ADR 0039): the agent the souls' {{chief_of_staff}} names, picked in Settings → Agents. NULL
-- (none picked, or a deleted agent): the placeholder stays as written, so a goal assigned to it is refused, never misplaced.
ALTER TABLE owner ADD COLUMN chief_of_staff_id INTEGER REFERENCES agent (id);

-- An existing instance keeps reporting where it did. Before the placeholder, a soul named its chief of staff as
-- "`assignee` `<name>`" (the dispatch and curator souls): the one live agent some other live agent's soul
-- names so is picked. None, or more than one: nothing is.
UPDATE owner SET chief_of_staff_id = (
    SELECT CASE WHEN count(*) = 1 THEN min(a.id) END FROM agent a
    WHERE a.deleted_at IS NULL AND EXISTS (
        SELECT 1 FROM agent s WHERE s.deleted_at IS NULL AND s.id <> a.id
            AND instr(lower(s.soul_md), lower('`assignee` `' || a.name || '`')) > 0))
WHERE id = 1;
