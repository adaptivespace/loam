-- The setup link's token (ADR 0050): one at a time, while no account exists. Kept in the database, not in the
-- process, so `loam setup-link` (install.sh, scripts/setup-link.sh) can make a fresh one beside the running server.
-- Only its sha256 is stored, as a session's is: the token itself is in the link the installer printed, and nowhere here.
CREATE TABLE setup_token (
    id          INTEGER PRIMARY KEY CHECK (id = 1),  -- one: a new token replaces the one before
    token_hash  TEXT NOT NULL,                       -- sha256 hex of the token
    expires_at  TEXT NOT NULL                        -- ISO-8601 UTC, ms (loam.auth._iso)
);
