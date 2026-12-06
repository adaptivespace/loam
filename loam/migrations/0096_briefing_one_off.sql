-- The template each Send one now is for (ADR 0044's amendment): its one-off *Daily briefing* task by its goal id,
-- so deleting a template finds its open one-offs by this row, not by the wording of their notes, and a run of one knows
-- its template. No foreign key to the goal, as goals are purged (briefing_template.task_id has none either).
CREATE TABLE briefing_one_off (
    goal_id      TEXT PRIMARY KEY,
    template_id  INTEGER NOT NULL REFERENCES briefing_template (id)
);

-- The one-offs made before this table, each by the line its notes end with (loam.briefing.ONE_OFF as an earlier issue wrote it):
-- "This one is for template N: call `briefing_inputs` …". ": call" ends the number, so template 1 never takes 10's.
INSERT INTO briefing_one_off (goal_id, template_id)
    SELECT g.id, t.id FROM goal g JOIN briefing_template t
        ON g.notes_md LIKE '%' || char(10) || 'This one is for template ' || t.id || ': call %'
    WHERE g.title = 'Daily briefing' AND g.recur_freq IS NULL;
