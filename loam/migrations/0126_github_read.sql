-- The GitHub requests agents' reads cost (loam.github_read): one row a request, but a 304 (free on GitHub's rate
-- limit), so an agent's reads stop at READS_PER_HOUR in a rolling hour. Not in gateway_log: that's the audit of what
-- agents send, shown and kept a year; a read is no action, and 300 an hour an agent would bury it. Each request deletes
-- the rows an hour old, so the table holds the last hour only. No id: a row is counted, never named.
CREATE TABLE github_read (
    agent_id INTEGER NOT NULL,
    at       TEXT NOT NULL
);
CREATE INDEX github_read_agent_at ON github_read (agent_id, at);
CREATE INDEX github_read_at ON github_read (at);
