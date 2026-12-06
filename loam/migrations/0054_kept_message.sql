-- A message a contact's history links: loam's own copy, so the entry still opens it after the message's 30 days
-- (gateway.purge) and after it's deleted at the provider (a sync takes the item away then). `envelope_json` is the
-- message as loam lists it (inbound.message_json, without a body); `body` its full text, fetched from the connector
-- once (NULL until then, or when the connector no longer had it), at most inbound.BODY_MAX characters. Kept while an
-- entry links it; once none does, gone with the daily purge when its 30 days from `stored_at` are over.
CREATE TABLE kept_message (
    item_id        INTEGER PRIMARY KEY,          -- the message's item id (an item id is never reused), the item gone or not
    envelope_json  TEXT NOT NULL,
    body           TEXT,
    truncated      INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1)),
    stored_at      TEXT NOT NULL,                -- when loam first stored the message (its item's fetched_at): its 30 days count from here
    kept_at        TEXT NOT NULL
);
