-- Forgot your password (loam.password_reset): every request for a reset link from the login page, refused ones
-- aside, so the rate limits can count them (an hour's, from one address and overall). A request that sent a link holds
-- its token's sha256 (the token itself is only in the mail) and when it expires; it's used once, or ended by a newer
-- link or a reset (`revoked_at`). One that sent none (not your address, or loam can't send mail) has no hash: the answer
-- was the same. Ids are never reused (AUTOINCREMENT).
CREATE TABLE password_reset (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    requested_at  TEXT NOT NULL,          -- ISO-8601 UTC, ms (loam.auth._iso)
    ip            TEXT,                   -- loam.auth.client_ip
    token_hash    TEXT UNIQUE,            -- sha256 hex of the link's token; NULL: no link was sent
    expires_at    TEXT,
    used_at       TEXT,
    revoked_at    TEXT,                   -- a newer link, a reset, or its last try (loam.password_reset.WRONG_CODES) wrong
    codes_tried   INTEGER NOT NULL DEFAULT 0,  -- codes tried with this link, claimed each before it's checked
    CHECK ((token_hash IS NULL) = (expires_at IS NULL))
);

CREATE INDEX password_reset_requested ON password_reset (requested_at);
