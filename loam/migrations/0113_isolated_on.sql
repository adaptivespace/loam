-- The isolation rule (4b, ADR 0063): a run of an agent isolated on a private repository X (agents.isolation)
-- records X's source id at its start, a latch that only ever turns off (agents.taint, agents.pin), as `restricted` only
-- ever turns on; null for a run that isn't, every run before this one included. No foreign key, like the rest of the
-- audit: a source deleted later leaves the id, which is never reused.
ALTER TABLE agent_run ADD COLUMN isolated_on INTEGER;

-- The run that wrote a comment (an agent's, in a run), so a run isolated on X can tell its own comments from a run
-- isolated on X (agents.placed) from anything else; null for yours, an agent's own token, and every comment before this.
ALTER TABLE comment ADD COLUMN run_id INTEGER;
