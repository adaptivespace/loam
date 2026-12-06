-- Try it (loam.briefing_trial, ADR 0043's amendment): one section of the daily briefing, written by the agent that
-- writes the briefing from yesterday's inputs, shown in Settings → Daily briefing and nothing else: no briefing row, no
-- mail, no version. Short-lived: the newest only, and none past a day. Ids are AUTOINCREMENT: never reused (docs/DESIGN.md).
--
-- `config_json` is what was tried: the page's configuration as it stood (saved or not, the owner's own), with that one
-- section alone; `goal_id` the one-off task that tells the agent. `status`: 'waiting' until the agent answers ('done',
-- with `text`, the section as the mail's text part says it, '' when it was left out) or `expires_at` passes ('expired').
-- At most one waits (the partial index): a second Try it is refused until it ends. No foreign keys, like the briefing's:
-- a trial outlives its agent, its run and its task.
CREATE TABLE briefing_trial (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id     INTEGER NOT NULL,
    goal_id      TEXT,
    date         TEXT NOT NULL,
    config_json  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('waiting', 'done', 'expired')),
    text         TEXT,
    run_id       INTEGER,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    ended_at     TEXT
);
CREATE UNIQUE INDEX briefing_trial_waiting ON briefing_trial (status) WHERE status = 'waiting';
