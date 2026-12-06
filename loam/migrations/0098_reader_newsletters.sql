-- The Reader's newsletters, each by its sender, the From address its issues come from (a document's `sender`,
-- lowercase): what you made of it. A sender with no row is listed all the same, from its documents; a row is only
-- what you set: the name you gave it, and when you unsubscribed and how. Its issues stay in the library either way.
CREATE TABLE reader_newsletter (
    sender           TEXT PRIMARY KEY CHECK (sender = lower(sender)),  -- the From address, lowercase
    name             TEXT,              -- yours; null: the newest issue's From name
    unsubscribed_at  TEXT,              -- when you unsubscribed (UTC ISO), null while subscribed
    unsubscribed_by  TEXT CHECK (unsubscribed_by IN ('one_click', 'link', 'mailto')),  -- how
    CHECK ((unsubscribed_at IS NULL) = (unsubscribed_by IS NULL))  -- when and how, both or neither
) WITHOUT ROWID;
