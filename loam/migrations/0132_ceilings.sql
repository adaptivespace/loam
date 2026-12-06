-- Per-task ceilings and #private goals (ADR 0066's amendment; loam.levels, loam.agents, loam.goals).
--
-- A task (a goal assigned to an agent, recurring or not) may have a ceiling at or below its agent's clearance (a rank:
-- 0 standard, 1 restricted, 2 private; NULL: none, the agent's clearance). A run started for it gets the lowest ceiling
-- among the tasks it starts with, kept on the run; everything above it is hidden from that run. Series-wide: every row of
-- a series holds it, as the assignee is.
--
-- A goal marked #private (the owner's marker, not a tag) is `private` whatever your goals' level is, and so is every
-- subgoal: the marker is stored on each row (`private`), set on the whole subtree when it's marked, and on a goal made
-- or moved under a marked one, so moving it never unmarks it. Hidden from every run below `private`.
--
-- Columns only: nothing is rebuilt, ids and every other constraint stay. Each CHECK is its column's own.

ALTER TABLE goal ADD COLUMN private INTEGER NOT NULL DEFAULT 0 CHECK (private IN (0, 1));
ALTER TABLE goal ADD COLUMN ceiling INTEGER CHECK (ceiling BETWEEN 0 AND 2);
ALTER TABLE agent_run ADD COLUMN ceiling INTEGER CHECK (ceiling BETWEEN 0 AND 2);
