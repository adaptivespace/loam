-- Timed tasks: an assigned goal reaches its agent's inbox at the goal's own date and time, not before.
--
-- A pick-up is an assignment whose `assigned` inbox item hasn't been handed out yet: a day goal with a start time,
-- or a recurring goal (one item per occurrence, at its time or when its period starts). Goals without a time still
-- get their item at once, as before. Nothing here stores the time: it's read from the goal when items are handed
-- out (loam.inbox.release), so moving or retiming the goal moves the pick-up with it. Keyed by the goal's ULID (a
-- series: its root), never reused (docs/DESIGN.md); one assignee per goal, so one pick-up per goal.
CREATE TABLE pickup (
    goal_id      TEXT PRIMARY KEY,                    -- a goal, or a series root
    agent_id     INTEGER NOT NULL REFERENCES agent (id),
    author_id    INTEGER NOT NULL,                    -- who assigned it: 0 you, > 0 an agent
    chain_depth  INTEGER NOT NULL CHECK (chain_depth >= 0),
    created_at   TEXT NOT NULL,                       -- when it was assigned
    next_date    TEXT                                 -- a series: occurrences before this day's period are handed out;
                                                      -- NULL: from the day it was assigned
);

-- Series assigned before this migration get their occurrences from today on, as if assigned by you now.
INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at)
    SELECT coalesce(g.series_root_id, g.id), max(g.assignee_id), 0, 0, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
    FROM goal g JOIN agent a ON a.id = g.assignee_id AND a.deleted_at IS NULL
    WHERE g.recur_freq IS NOT NULL AND g.deleted_at IS NULL
    GROUP BY coalesce(g.series_root_id, g.id);
