-- Shared calendars: goals published as read-only ICS feeds at /feeds/<token>.ics.
-- The token is looked up by its sha256 and kept Fernet-encrypted so Settings can show the link again;
-- a leaked backup yields no live URL.

CREATE TABLE feed (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,      -- never reused: UIDs derive from it
    name             TEXT NOT NULL,                        -- X-WR-CALNAME: subscribers see it
    prefix           TEXT NOT NULL,                        -- 'tcal_' + 4 chars, shown instead of the token
    token_hash       TEXT NOT NULL UNIQUE,                 -- sha256 hex of the token
    token_enc        TEXT NOT NULL,                        -- Fernet under LOAM_TOTP_KEY
    tags_json        TEXT NOT NULL DEFAULT '[]',           -- any of these tag keys; at least one unless all_goals
    all_goals        INTEGER NOT NULL DEFAULT 0 CHECK (all_goals IN (0, 1)),
    horizons_json    TEXT NOT NULL DEFAULT '["day"]',
    detail           TEXT NOT NULL DEFAULT 'titles' CHECK (detail IN ('full', 'titles', 'busy')),
    include_done     INTEGER NOT NULL DEFAULT 1 CHECK (include_done IN (0, 1)),
    include_linked   INTEGER NOT NULL DEFAULT 1 CHECK (include_linked IN (0, 1)),
    created_at       TEXT NOT NULL,
    last_fetched_at  TEXT,
    last_fetched_ua  TEXT                                  -- capped at 200 characters
);
