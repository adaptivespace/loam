-- Targets (out; loam.targets, ADR 0067): addresses of yours that loam calls, signed, when something happens.
-- The address and the signing secret are sealed (loam.secrets.Stored, each under a label of its own): write-only, and
-- `host` is all of the address that's ever shown or logged. Ids are never reused (AUTOINCREMENT).
CREATE TABLE webhook_target (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    host         TEXT NOT NULL,
    url_enc      TEXT NOT NULL,
    secret_enc   TEXT NOT NULL,           -- the whsec_ secret, shown once
    own_network  INTEGER NOT NULL DEFAULT 0 CHECK (own_network IN (0, 1)),  -- "This is on my own network"
    events_json  TEXT NOT NULL,           -- the events it takes, a JSON list
    enabled      INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    health       TEXT NOT NULL DEFAULT 'ok' CHECK (health IN ('ok', 'needs_attention')),
    last_error   TEXT,                    -- why the last dropped delivery was dropped, in plain words, by host
    created_at   TEXT NOT NULL,
    modified_at  TEXT NOT NULL
);

-- One event for one target, written in the transaction of the change it reports. Pending until it went through or was
-- dropped; from then on only its status, tries, answer and times are kept, for 30 days. `msg_id` is its webhook-id, a
-- ULID, the same on every try.
CREATE TABLE webhook_delivery (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    target_id   INTEGER NOT NULL REFERENCES webhook_target (id) ON DELETE CASCADE,
    msg_id      TEXT NOT NULL UNIQUE,
    event       TEXT NOT NULL,
    body        TEXT,                     -- what's sent, while pending only
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'dropped')),
    tries       INTEGER NOT NULL DEFAULT 0,
    answer      INTEGER,                  -- the last try's HTTP status; NULL when none came
    created_at  TEXT NOT NULL,
    next_at     TEXT,                     -- the next try, while pending
    done_at     TEXT,
    CHECK ((status = 'pending') = (body IS NOT NULL AND next_at IS NOT NULL))
);

CREATE INDEX webhook_delivery_due ON webhook_delivery (next_at) WHERE status = 'pending';
CREATE INDEX webhook_delivery_target ON webhook_delivery (target_id, id);
CREATE INDEX webhook_delivery_created ON webhook_delivery (created_at);
