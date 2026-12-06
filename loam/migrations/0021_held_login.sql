-- The ChatGPT login for OpenCode agents (ADR 0006) moves from Infisical into loam's own database: Infisical's
-- plan here has no custom roles, so loam can't be allowed to write just that one secret, and every refresh replaces
-- it. Stored encrypted with LOAM_TOTP_KEY (Fernet), the key loam already keeps the TOTP secret and the shared
-- calendars' links with; the key lives in Infisical /Titan, never in the database or its backups.
CREATE TABLE held_secret (
    name         TEXT PRIMARY KEY,                -- 'chatgpt_login'
    value_enc    TEXT NOT NULL,                   -- Fernet token of the JSON login
    modified_at  TEXT NOT NULL
) WITHOUT ROWID;
