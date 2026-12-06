-- Recovery codes (ADR 0052): ten one-time codes, each a way in with the password in place of the
-- authenticator's 6-digit code. Made at setup, and anew from Settings with a fresh 6-digit code, which deletes the set
-- before. Stored as argon2id hashes (loam.auth.code_hasher): a code is shown once and kept nowhere in clear text. An instance
-- set up before this has none until its owner makes a set.
CREATE TABLE recovery_code (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused
    code_hash   TEXT NOT NULL,                      -- argon2id of the code, without its dashes, lower case
    created_at  TEXT NOT NULL,                      -- when its set was made (ISO-8601 UTC, ms)
    used_at     TEXT                                -- when a login used it; a used code never works again
);

-- A login attempt made with a recovery code, failed or not: the audit says a code was tried, and used.
ALTER TABLE login_attempt ADD COLUMN recovery INTEGER NOT NULL DEFAULT 0 CHECK (recovery IN (0, 1));
