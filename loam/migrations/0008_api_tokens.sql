-- API tokens: named bearer tokens for agents, read and/or write. Only the sha256 of a token
-- is stored; the token itself is shown once. Revoking deletes the row: the name lives on in created_by / author.

CREATE TABLE api_client (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- the principal: author / created_by of what the token writes
    prefix        TEXT NOT NULL,                        -- 'loam_<slug>_' + 4 chars: shown in the UI and logs instead of the token
    token_hash    TEXT NOT NULL UNIQUE,                 -- sha256 hex of the whole token
    can_read      INTEGER NOT NULL CHECK (can_read IN (0, 1)),
    can_write     INTEGER NOT NULL CHECK (can_write IN (0, 1)),
    created_at    TEXT NOT NULL,
    last_used_at  TEXT,
    last_used_ip  TEXT,
    CHECK (can_read OR can_write)
);
