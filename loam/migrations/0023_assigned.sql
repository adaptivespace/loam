-- Goals `assigned`: an agent that reads only the goals assigned to it, their subgoals and their comments,
-- instead of all of them. A scope of its own beside `read` (all goals), never both: the bearer gate lets it through
-- only to the routes that narrow what they answer to its goals, so a route nobody narrowed answers 403, not
-- everything. Reading all goals (or contacts) counts as reading a private source; reading assigned goals doesn't,
-- since assigning a goal is a decision to share it. Off for every agent; versioned with the rest of the definition.
ALTER TABLE agent ADD COLUMN can_assigned INTEGER NOT NULL DEFAULT 0 CHECK (can_assigned IN (0, 1) AND NOT (can_assigned AND can_read));
