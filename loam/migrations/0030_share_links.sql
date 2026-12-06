-- Public share links (ADR 0015): one Reader article and its highlighted passages at /s/<token>, without a login,
-- for 14 days or until revoked. Only the token's sha256 is kept, so a link is shown once, when it's made. The link holds
-- its own copy of the article's sanitised text, made when it was made, so archiving the article (which drops loam's
-- `text:`) doesn't end it; the copy goes with the row. A link still goes with its document: deleted in Reader, moved
-- to Feed or its integration deleted, the `doc:` item goes and takes its links with it. A revoked or expired link is
-- deleted, not kept; AUTOINCREMENT, so its id is never handed out again.

CREATE TABLE share_link (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id          INTEGER NOT NULL REFERENCES item (id) ON DELETE CASCADE,  -- the document's `doc:<id>` item; since migration 106, or a vault's note's
    token_hash       TEXT NOT NULL UNIQUE,                                     -- sha256 hex of the token
    created_at       TEXT NOT NULL,
    expires_at       TEXT NOT NULL,                                            -- created_at + 14 days, checked on every request
    html             TEXT NOT NULL,                                            -- the article's sanitised text when the link was made
    image_keys_json  TEXT NOT NULL DEFAULT '[]',                               -- its images' keys (html.image_key): all the image route serves
    views            INTEGER NOT NULL DEFAULT 0,                               -- pages served, for you to notice a link travelling
    last_viewed_at   TEXT
);
CREATE INDEX share_link_item ON share_link (item_id);
