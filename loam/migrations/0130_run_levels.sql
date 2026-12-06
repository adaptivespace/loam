-- A run's level, and marks as levels (ADR 0066 part 1, loam.agents, loam.levels): a run is at the highest level
-- (a rank: 0 standard, 1 restricted, 2 private) it started at or was raised to, and writes and sends only to destinations
-- at its level or above. What a run writes that another agent reads later carries its level, in place of the yes/no
-- `restricted` mark. The owner's answer of 2026-12-01: an old restricted mark, a run in progress now and (in code) a
-- conclusion with no record are `restricted`, rank 1. Isolation (ADR 0063 part 4b) is gone, and its latch with it.
--
-- Each `restricted` column's CHECK is its own (a column constraint), so the column drops with it and nothing is rebuilt:
-- ids, foreign keys and every other CHECK stay as they are. The one index on a mark is made again on the level.

ALTER TABLE agent_run ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
ALTER TABLE agent_run ADD COLUMN level_why TEXT;  -- what put it at its level, in words: a refusal says it
UPDATE agent_run SET level = 1, level_why = 'data read before levels' WHERE restricted = 1;
UPDATE agent_run SET level = 1, level_why = coalesce(level_why, 'data read before levels') WHERE status = 'running';  -- fail closed
ALTER TABLE agent_run DROP COLUMN restricted;
ALTER TABLE agent_run DROP COLUMN isolated_on;

ALTER TABLE inbox_item ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
UPDATE inbox_item SET level = restricted;
ALTER TABLE inbox_item DROP COLUMN restricted;

ALTER TABLE comment ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
UPDATE comment SET level = restricted;
ALTER TABLE comment DROP COLUMN restricted;

ALTER TABLE pickup ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
UPDATE pickup SET level = restricted;
ALTER TABLE pickup DROP COLUMN restricted;

ALTER TABLE conversation ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
UPDATE conversation SET level = restricted;
ALTER TABLE conversation DROP COLUMN restricted;

-- memory and memory_message had no default (each write says its mark); a level one forgets fails closed.
ALTER TABLE memory ADD COLUMN level INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 0 AND 2);
UPDATE memory SET level = restricted;
ALTER TABLE memory DROP COLUMN restricted;

DROP INDEX memory_message_session;
ALTER TABLE memory_message ADD COLUMN level INTEGER NOT NULL DEFAULT 1 CHECK (level BETWEEN 0 AND 2);
UPDATE memory_message SET level = restricted;
ALTER TABLE memory_message DROP COLUMN restricted;
CREATE INDEX memory_message_session ON memory_message (session) WHERE level > 0;

ALTER TABLE memory_episode ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);
UPDATE memory_episode SET level = restricted;
ALTER TABLE memory_episode DROP COLUMN restricted;

ALTER TABLE outbox ADD COLUMN level INTEGER NOT NULL DEFAULT 0 CHECK (level BETWEEN 0 AND 2);  -- the run's as it wrote a GitHub draft
UPDATE outbox SET level = restricted;
ALTER TABLE outbox DROP COLUMN restricted;
ALTER TABLE outbox DROP COLUMN isolated_on;
