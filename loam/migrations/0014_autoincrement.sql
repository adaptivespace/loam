-- Identifiers are never reused (docs/DESIGN.md). A plain INTEGER PRIMARY KEY hands the highest id out again once that row
-- is deleted, so a new integration could take a deleted one's id, and with it the edits that id is the author of
-- (a sync's principal id is minus its integration's id). Every such table is rebuilt as AUTOINCREMENT, keeping its
-- ids, and its sequence starts above the highest id anything still mentions, not just the highest row left.
-- Foreign keys are off while this runs and checked before it commits (db.migrate), as SQLite documents for rebuilds.

-- The highest id ever seen, before anything changes.
CREATE TEMP TABLE seed (name TEXT PRIMARY KEY, seq INTEGER NOT NULL);
INSERT INTO seed SELECT 'integration', max(
    coalesce((SELECT max(id) FROM integration), 0),
    coalesce((SELECT max(integration_id) FROM integration_source), 0),
    coalesce((SELECT max(integration_id) FROM integration_log), 0),
    coalesce((SELECT -min(p) FROM (SELECT created_by_id AS p FROM goal UNION ALL SELECT modified_by_id FROM goal
                                   UNION ALL SELECT modified_by_id FROM goal_occurrence UNION ALL SELECT created_by_id FROM item_goal_link
                                   UNION ALL SELECT principal_id FROM integration_log) WHERE p < 0), 0));
INSERT INTO seed SELECT 'integration_source', max(
    coalesce((SELECT max(id) FROM integration_source), 0),
    coalesce((SELECT max(source_id) FROM item), 0),
    coalesce((SELECT max(source_id) FROM item_goal_link), 0));
INSERT INTO seed SELECT 'item', coalesce((SELECT max(id) FROM item), 0);
INSERT INTO seed SELECT 'integration_log', coalesce((SELECT max(id) FROM integration_log), 0);
INSERT INTO seed SELECT 'tag', max(coalesce((SELECT max(id) FROM tag), 0), coalesce((SELECT max(tag_id) FROM goal_tag), 0));
INSERT INTO seed SELECT 'login_attempt', coalesce((SELECT max(id) FROM login_attempt), 0);

-- What ON DELETE CASCADE would already have removed, were there any: rows whose parent is gone.
DELETE FROM integration_source WHERE integration_id NOT IN (SELECT id FROM integration);
DELETE FROM integration_log WHERE integration_id NOT IN (SELECT id FROM integration);
DELETE FROM item WHERE source_id NOT IN (SELECT id FROM integration_source);
DELETE FROM item_goal_link WHERE source_id NOT IN (SELECT id FROM integration_source);

CREATE TABLE integration_new (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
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
INSERT INTO integration_new (id, kind, name, permission, default_tags_json, config_json, secret_refs_json, interval_s, enabled,
                             health, last_run_at, last_success_at, last_error, consecutive_failures, next_run_at, attention_ack_at,
                             created_at, modified_at)
    SELECT id, kind, name, permission, default_tags_json, config_json, secret_refs_json, interval_s, enabled,
           health, last_run_at, last_success_at, last_error, consecutive_failures, next_run_at, attention_ack_at,
           created_at, modified_at FROM integration;
DROP TABLE integration;
ALTER TABLE integration_new RENAME TO integration;

CREATE TABLE integration_source_new (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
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
    time_block            INTEGER NOT NULL DEFAULT 0 CHECK (time_block IN (0, 1)),
    UNIQUE (integration_id, remote_id)
);
INSERT INTO integration_source_new (id, integration_id, remote_id, name, color, visible, permission_override, tags_override_json,
                                    cursor, http_validator, pending_deletes_json, last_synced_at, time_block)
    SELECT id, integration_id, remote_id, name, color, visible, permission_override, tags_override_json,
           cursor, http_validator, pending_deletes_json, last_synced_at, time_block FROM integration_source;
DROP TABLE integration_source;
ALTER TABLE integration_source_new RENAME TO integration_source;
CREATE UNIQUE INDEX integration_source_one_time_block ON integration_source (time_block) WHERE time_block = 1;

CREATE TABLE item_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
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
INSERT INTO item_new (id, source_id, remote_key, item_type, title, starts_at, ends_at, start_date, end_date, all_day, location, url,
                      etag, content_hash, data_json, fetched_at)
    SELECT id, source_id, remote_key, item_type, title, starts_at, ends_at, start_date, end_date, all_day, location, url,
           etag, content_hash, data_json, fetched_at FROM item;
DROP TABLE item;
ALTER TABLE item_new RENAME TO item;
CREATE INDEX item_timed ON item (source_id, starts_at) WHERE starts_at IS NOT NULL;
CREATE INDEX item_dated ON item (source_id, start_date) WHERE start_date IS NOT NULL;

CREATE TABLE integration_log_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    integration_id  INTEGER NOT NULL REFERENCES integration (id) ON DELETE CASCADE,
    at              TEXT NOT NULL,
    trigger         TEXT NOT NULL CHECK (trigger IN ('schedule', 'manual', 'write')),
    action          TEXT NOT NULL CHECK (action IN ('sync', 'write', 'discover')),
    outcome         TEXT NOT NULL CHECK (outcome IN ('ok', 'warning', 'error', 'conflict')),
    counts_json     TEXT,                                    -- {added, updated, deleted, unchanged}
    message         TEXT,                                    -- scrubbed of secret values
    details_json    TEXT,                                    -- warnings, per-source results, a conflict's rejected fields
    acknowledged    INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0, 1)),
    principal_id    INTEGER                                  -- who caused a write (docs/DESIGN.md); shown as " by <name>"
);
INSERT INTO integration_log_new (id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id)
    SELECT id, integration_id, at, trigger, action, outcome, counts_json, message, details_json, acknowledged, principal_id FROM integration_log;
DROP TABLE integration_log;
ALTER TABLE integration_log_new RENAME TO integration_log;
CREATE INDEX integration_log_at ON integration_log (integration_id, at);

CREATE TABLE tag_new (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    key      TEXT NOT NULL UNIQUE,   -- lowercase
    display  TEXT NOT NULL,
    pinned   INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    badge    TEXT,
    sort     REAL NOT NULL DEFAULT 0
);
INSERT INTO tag_new (id, key, display, pinned, badge, sort) SELECT id, key, display, pinned, badge, sort FROM tag;
DROP TABLE tag;
ALTER TABLE tag_new RENAME TO tag;

CREATE TABLE login_attempt_new (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,             -- orders attempts within the same millisecond
    at        TEXT NOT NULL,
    ip        TEXT,
    username  TEXT,
    success   INTEGER NOT NULL CHECK (success IN (0, 1)),
    locked    INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),   -- rejected by a lockout; credentials not checked
    cleared   INTEGER NOT NULL DEFAULT 0 CHECK (cleared IN (0, 1))   -- set by `loam unlock`; row kept for the audit trail
);
INSERT INTO login_attempt_new (id, at, ip, username, success, locked, cleared)
    SELECT id, at, ip, username, success, locked, cleared FROM login_attempt;
DROP TABLE login_attempt;
ALTER TABLE login_attempt_new RENAME TO login_attempt;
CREATE INDEX login_attempt_ip ON login_attempt (ip, at);
CREATE INDEX login_attempt_username ON login_attempt (username, at);

-- Each sequence starts above the highest id ever seen (sqlite_sequence has no unique name, so replace, don't add).
DELETE FROM sqlite_sequence WHERE name IN (SELECT name FROM seed) OR name IN (SELECT name || '_new' FROM seed);
INSERT INTO sqlite_sequence (name, seq) SELECT name, seq FROM seed WHERE seq > 0;
DROP TABLE seed;
