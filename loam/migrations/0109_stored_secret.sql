-- loam's own secret store (ADR 0061): an integration's secret saved in the browser, kept here encrypted
-- with AES-256-GCM under a key derived from LOAM_TOTP_KEY (HKDF, "loam stored_secret v1"), which is never in the
-- database or a backup. SecretStore.resolve reads it after Infisical and the environment. Write-only: no route answers a
-- value.
CREATE TABLE stored_secret (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused: a name removed and saved again gets a new one
    name       TEXT NOT NULL UNIQUE,               -- the reference an integration names, e.g. CALDAV_PASSWORD
    value_enc  TEXT NOT NULL,                      -- 'v1.' + base64url(nonce ‖ ciphertext and tag); the name is its associated data
    saved_at   TEXT NOT NULL                       -- ISO-8601 UTC, ms (SQLite's clock)
);

-- The audit: every save, replace and removal, by name, never by value. Kept a year, like gateway_log; secrets.purge
-- deletes older rows with the very expression the delete trigger checks, so the two never disagree.
CREATE TABLE secret_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,                      -- ISO-8601 UTC, ms (SQLite's clock, as the trigger reads it)
    secret_id  INTEGER NOT NULL,                   -- stored_secret's id then; no foreign key, a removed row goes
    name       TEXT NOT NULL,
    action     TEXT NOT NULL CHECK (action IN ('saved', 'replaced', 'removed')),
    ip         TEXT,
    session    TEXT                                -- the 16 characters Settings → Sessions shows for it
);

CREATE TRIGGER secret_log_no_update BEFORE UPDATE ON secret_log
BEGIN
    SELECT RAISE(ABORT, 'secret_log is append-only');
END;

CREATE TRIGGER secret_log_kept_a_year BEFORE DELETE ON secret_log
WHEN OLD.at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')
BEGIN
    SELECT RAISE(ABORT, 'secret_log keeps a row for a year');
END;
