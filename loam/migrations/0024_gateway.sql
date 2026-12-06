-- The channel gateway's core (ADR 0009). Agents send through loam, never holding a
-- credential, under one policy written as plain code (loam.gateway). No connector exists yet: email is the first.
--
-- An account is an integration of a channel connector (its credentials by SecretStore reference, its resources as
-- integration_source rows, its sync, health and log) plus this row: what the gateway needs to decide. One id for both,
-- from integration's AUTOINCREMENT, so a deleted account's id never comes back (a stale grant on it can't attach to a
-- new one). WITHOUT ROWID, so it has no key of its own to reuse.
CREATE TABLE account (
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    type            TEXT NOT NULL CHECK (type IN ('yours', 'agent', 'shared')),
    sensitivity     TEXT NOT NULL CHECK (sensitivity IN ('private', 'normal')),   -- reading a private one taints the agent
    agent_id        INTEGER REFERENCES agent (id),                                -- type agent: the one agent it belongs to
    ceiling         TEXT NOT NULL CHECK (ceiling IN ('read', 'draft', 'send')),   -- the most any grant on it can do
    CHECK ((type = 'agent') = (agent_id IS NOT NULL)),
    CHECK (type <> 'yours' OR ceiling = 'read'),        -- nothing is ever sent from your own accounts
    CHECK (type <> 'agent' OR ceiling = 'send'),
    PRIMARY KEY (integration_id)
) WITHOUT ROWID;

-- Grants are part of the agent's definition, versioned with it: [{account_id, level, resources}] where
-- resources (source ids) is null for the whole account. The sends per hour beyond which its messages wait for you.
ALTER TABLE agent ADD COLUMN grants_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE agent ADD COLUMN max_sends_per_hour INTEGER NOT NULL DEFAULT 10 CHECK (max_sends_per_hour BETWEEN 1 AND 1000);

-- Who may receive, per channel: an agent's allowlist, or with agent_id 0 your own addresses (a principal id: 0 is you,
-- so no foreign key). A restricted agent sends only to yours. Only you edit either, from your browser session.
CREATE TABLE recipient (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id    INTEGER NOT NULL,
    channel     TEXT NOT NULL,
    address     TEXT NOT NULL,                     -- as the gateway compares it: trimmed, lowercase
    created_at  TEXT NOT NULL,
    UNIQUE (agent_id, channel, address)
);

-- Waiting for approval: a message the policy held, with the reason, exactly as it will go out if you press Send.
-- Nothing in it ever changes but its status. 'sending' while an approval is with the connector, so a second click
-- can't send it twice.
CREATE TABLE outbox (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id         INTEGER NOT NULL REFERENCES agent (id),
    account_id       INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    recipients_json  TEXT NOT NULL,
    subject          TEXT,
    body             TEXT NOT NULL,
    in_reply_to      TEXT,
    content_hash     TEXT NOT NULL,
    reason           TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'held' CHECK (status IN ('held', 'sending', 'sent', 'discarded')),
    error            TEXT,                          -- why the last Send failed at the connector
    created_at       TEXT NOT NULL,
    decided_at       TEXT
);
CREATE INDEX outbox_status ON outbox (status, created_at);

-- The audit: every send, refusal, hold, approval and discard, with a content hash and never the text (held drafts
-- keep theirs in outbox). No foreign keys: it outlives accounts and agents, for a year.
CREATE TABLE gateway_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    at               TEXT NOT NULL,
    agent_id         INTEGER NOT NULL,
    account_id       INTEGER NOT NULL,
    channel          TEXT NOT NULL,
    action           TEXT NOT NULL CHECK (action IN ('sent', 'refused', 'held', 'approved', 'discarded', 'failed')),
    recipients_json  TEXT NOT NULL,
    content_hash     TEXT NOT NULL,
    reason           TEXT,                          -- a refusal's code and message, a hold's reasons, a failure's error
    outbox_id        INTEGER,
    by_id            INTEGER NOT NULL               -- who acted: the agent, or you (0) for an approval or discard
);
CREATE INDEX gateway_log_agent ON gateway_log (agent_id, channel, action, at);
CREATE INDEX gateway_log_at ON gateway_log (at);
