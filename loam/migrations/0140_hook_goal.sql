-- A goal a hook set to Make a task made (ADR 0034's amendment; loam.integrations.push._to_goals): its hook
-- and the sender's `key`, so the same key again changes that goal, never makes another, and the hook's cap counts the
-- goals it made that are open. A call without a key: NULL, a goal of its own each time. It goes with its hook (the goals
-- stay yours); no foreign key to the goal, as unplanned has none: goals are purged 30 days after a delete, and a key
-- whose goal is gone stays taken (409 gone).
CREATE TABLE hook_goal (
    goal_id         TEXT PRIMARY KEY,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    key             TEXT,
    UNIQUE (integration_id, key)
);
