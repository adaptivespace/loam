-- Integration module (ADR 0003): generic tables shared by every kind. Secrets are references
-- (names in Infisical), never values. Items are what a source brings in (events now; messages and posts later).

CREATE TABLE integration (
    id                    INTEGER PRIMARY KEY,
    kind                  TEXT NOT NULL,                     -- key in KINDS: 'ics', later 'caldav', ...
    name                  TEXT NOT NULL,
    permission            TEXT NOT NULL CHECK (permission IN ('read', 'read_write')),
    default_tags_json     TEXT NOT NULL DEFAULT '[]',       -- tag keys applied to everything it brings in
    config_json           TEXT NOT NULL DEFAULT '{}',       -- non-secret config, validated by the kind's Config model
    secret_refs_json      TEXT NOT NULL DEFAULT '{}',       -- {field: SECRET_NAME}: references only
    interval_s            INTEGER NOT NULL DEFAULT 900 CHECK (interval_s >= 60),
    enabled               INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    health                TEXT NOT NULL DEFAULT 'disabled'
                          CHECK (health IN ('ok', 'warning', 'failing', 'needs_attention', 'disabled')),
    last_run_at           TEXT,
    last_success_at       TEXT,
    last_error            TEXT,                              -- scrubbed of secret values before it is stored
    consecutive_failures  INTEGER NOT NULL DEFAULT 0,
    next_run_at           TEXT,
    attention_ack_at      TEXT,                              -- the needs_attention badge is shown until this is later than last_run_at
    created_at            TEXT NOT NULL,
    modified_at           TEXT NOT NULL
);

CREATE TABLE integration_source (
    id                    INTEGER PRIMARY KEY,
    integration_id        INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    remote_id             TEXT NOT NULL,                     -- stable per kind (a calendar's id or href)
    name                  TEXT NOT NULL,
    color                 TEXT,
    visible               INTEGER NOT NULL DEFAULT 1 CHECK (visible IN (0, 1)),
    permission_override   TEXT CHECK (permission_override IN ('read')),   -- may only narrow
    tags_override_json    TEXT,                              -- NULL: the integration's default tags
    cursor                TEXT,                              -- delta kinds: where the next pull starts
    http_validator        TEXT,                              -- snapshot kinds: ETag / Last-Modified for conditional GET
    pending_deletes_json  TEXT,                              -- empty-snapshot guard: keys missing once, confirmed next run
    last_synced_at        TEXT,
    UNIQUE (integration_id, remote_id)
);

CREATE TABLE item (
    id            INTEGER PRIMARY KEY,
    source_id     INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    remote_key    TEXT NOT NULL,                             -- stable: uid, or uid|<recurrence id> for an instance
    item_type     TEXT NOT NULL,                             -- 'event' (later 'message', 'post')
    title         TEXT NOT NULL,
    starts_at     TEXT,                                      -- timed items: UTC ISO-8601
    ends_at       TEXT,
    start_date    TEXT,                                      -- all-day items: inclusive start, exclusive end
    end_date      TEXT,
    all_day       INTEGER NOT NULL DEFAULT 0 CHECK (all_day IN (0, 1)),
    location      TEXT,
    url           TEXT,
    etag          TEXT,
    content_hash  TEXT NOT NULL,
    data_json     TEXT NOT NULL DEFAULT '{}',                -- kind-specific extras (busy status, series uid, ...)
    fetched_at    TEXT NOT NULL,
    UNIQUE (source_id, remote_key)
);

CREATE INDEX item_timed ON item (source_id, starts_at) WHERE starts_at IS NOT NULL;
CREATE INDEX item_dated ON item (source_id, start_date) WHERE start_date IS NOT NULL;

-- Keyed by remote_key, not item.id, so a link survives the item being deleted and re-added by a sync.
CREATE TABLE item_goal_link (
    source_id   INTEGER NOT NULL REFERENCES integration_source (id) ON DELETE CASCADE,
    remote_key  TEXT NOT NULL,
    goal_id     TEXT NOT NULL,                               -- a goal id or an occurrence id; no FK (soft deletes, occurrences)
    created_at  TEXT NOT NULL,
    created_by  TEXT NOT NULL,
    PRIMARY KEY (source_id, remote_key, goal_id)
) WITHOUT ROWID;

CREATE INDEX item_goal_link_goal ON item_goal_link (goal_id);

CREATE TABLE integration_log (
    id              INTEGER PRIMARY KEY,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    at              TEXT NOT NULL,
    trigger         TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'write')),
    action          TEXT NOT NULL CHECK (action IN ('sync', 'write', 'discover')),
    outcome         TEXT NOT NULL CHECK (outcome IN ('ok', 'warning', 'error', 'conflict')),
    counts_json     TEXT,                                    -- {added, updated, deleted, unchanged}
    message         TEXT,                                    -- scrubbed of secret values
    details_json    TEXT,                                    -- warnings, per-source results, a conflict's rejected fields
    acknowledged    INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1))
);

CREATE INDEX integration_log_at ON integration_log (integration_id, at);
