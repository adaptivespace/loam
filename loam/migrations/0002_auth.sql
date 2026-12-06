-- Owner login: one owner, server-side sessions, login attempt log. Timestamps are ISO-8601 UTC ('...Z').

CREATE TABLE owner (
    id                 INTEGER PRIMARY KEY CHECK (id = 1),   -- single owner, enforced by the DB (setup race loses on insert)
    username           TEXT NOT NULL,
    password_hash      TEXT NOT NULL,                        -- argon2id
    totp_secret_enc    TEXT NOT NULL,                        -- Fernet under LOAM_TOTP_KEY
    totp_last_counter  INTEGER NOT NULL DEFAULT -1,          -- last accepted TOTP time step (replay guard)
    created_at         TEXT NOT NULL
);

CREATE TABLE session (
    id_hash       TEXT PRIMARY KEY,                          -- sha256 hex of the cookie value; the value itself is never stored
    csrf_token    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL,
    expires_at    TEXT NOT NULL,                             -- absolute expiry; idle expiry derives from last_seen_at
    user_agent    TEXT,
    ip            TEXT,
    revoked       INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0, 1))
);

CREATE TABLE login_attempt (
    id        INTEGER PRIMARY KEY,                           -- orders attempts within the same millisecond
    at        TEXT NOT NULL,
    ip        TEXT,
    username  TEXT,
    success   INTEGER NOT NULL CHECK (success IN (0, 1)),
    locked    INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),   -- rejected by a lockout; credentials not checked
    cleared   INTEGER NOT NULL DEFAULT 0 CHECK (cleared IN (0, 1))   -- set by `loam unlock`; row kept for the audit trail
);

CREATE INDEX login_attempt_ip ON login_attempt (ip, at);
CREATE INDEX login_attempt_username ON login_attempt (username, at);
