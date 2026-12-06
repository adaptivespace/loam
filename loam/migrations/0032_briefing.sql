-- The daily briefing (ADR 0016): every briefing an agent sends through loam, kept and shown on the Briefings page.
-- A re-run adds a row, never overwrites: several per date. Ids are AUTOINCREMENT: never reused (docs/DESIGN.md).
--
-- `inputs_json` is what loam gathered (loam.briefing.inputs) without the newsletters' text; `payload_json` what the agent
-- wrote; `html` and `text` the mail exactly as rendered. `status`: 'sending' from before the gateway is asked until its
-- answer is stored (a crash between leaves it so), then 'sent', 'held' (waiting in Approvals: `outbox_id`) or 'failed'
-- with the reason. `status` is what the gateway answered then: a held one you approve or discard later stays `held`
-- here, and what became of it is its draft's (`outbox_id`, purged 30 days after you decide) or the audit's
-- (`gateway_log_id`, kept a year). No foreign keys, like the audit: a briefing outlives its agent, its run and its draft.
CREATE TABLE briefing (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    date            TEXT NOT NULL,
    run_id          INTEGER,
    agent_id        INTEGER NOT NULL,
    inputs_json     TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    html            TEXT NOT NULL,
    text            TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('sending', 'sent', 'held', 'failed')),
    reason          TEXT,
    gateway_log_id  INTEGER,
    outbox_id       INTEGER,
    created_at      TEXT NOT NULL
);
CREATE INDEX briefing_date ON briefing (date, id);

-- A held message's HTML, sent as it was held when you approve it (NULL: plain text, as every agent's /send).
ALTER TABLE outbox ADD COLUMN html TEXT;
