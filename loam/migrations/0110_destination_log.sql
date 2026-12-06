-- The audit of where integrations send their secrets (ADR 0061's gate): every integration or account made with a
-- secret, and every change of its references or of the config that decides where it connects, each for a fresh 6-digit
-- code. By the integration's id and name and the fields that changed, never a value. Kept a year like secret_log, with
-- its triggers: no sync log row (integration_log keeps 200 an integration, a few days of syncs) and no cascade, so a
-- deleted integration's changes stay.
CREATE TABLE destination_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    at              TEXT NOT NULL,                  -- ISO-8601 UTC, ms (SQLite's clock, as the trigger reads it)
    integration_id  INTEGER NOT NULL,               -- no foreign key: kept after the integration goes
    name            TEXT NOT NULL,                  -- the integration's name then
    action          TEXT NOT NULL CHECK (action IN ('created', 'changed')),
    fields          TEXT NOT NULL,                  -- what changed, e.g. 'config.url, secret_refs.password': names only
    ip              TEXT,
    session         TEXT                            -- the 16 characters Settings → Sessions shows for it
);

CREATE TRIGGER destination_log_no_update BEFORE UPDATE ON destination_log
BEGIN
    SELECT RAISE(ABORT, 'destination_log is append-only');
END;

CREATE TRIGGER destination_log_kept_a_year BEFORE DELETE ON destination_log
WHEN OLD.at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')
BEGIN
    SELECT RAISE(ABORT, 'destination_log keeps a row for a year');
END;
