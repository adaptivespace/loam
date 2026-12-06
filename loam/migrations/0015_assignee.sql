-- Assigning goals to agents: at most one agent per goal, stored by id, so a rename shows at once and a
-- deleted agent's assignments stay, shown "<name> (deleted)" (agents are never hard-deleted, only tombstoned).
-- NULL means unassigned, which is yours. On a recurring goal every segment carries it: it's series-wide, like color.

ALTER TABLE goal ADD COLUMN assignee_id INTEGER REFERENCES agent (id);
CREATE INDEX goal_assignee ON goal (assignee_id) WHERE assignee_id IS NOT NULL;
