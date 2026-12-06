-- Subgoals: a parent, an order among siblings, and what deleting a parent changed on its
-- children so undo can put it back. Depth (at most 3 levels below a top-level goal) is enforced in the service.

ALTER TABLE goal ADD COLUMN parent_id TEXT;
ALTER TABLE goal ADD COLUMN sort_parent REAL NOT NULL DEFAULT 0;
ALTER TABLE goal ADD COLUMN restore_json TEXT;

CREATE INDEX goal_parent ON goal (parent_id, sort_parent) WHERE parent_id IS NOT NULL AND deleted_at IS NULL;
