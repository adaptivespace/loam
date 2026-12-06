-- Favorite highlights (loam.highlights): loam's own, as the daily review is (0060): kept on any library, never
-- sent to Readwise, read by agents (`favorite`), written by you alone. The table starts empty: a highlight gets its row
-- when you star it.

-- By the highlight's item (an item keeps its id through the detach, which changes only its integration's kind): a
-- highlight or document that leaves loam takes its favorite with it, as its review and share links go. Its own table,
-- not the item's data_json, so no sync can overwrite it.
CREATE TABLE highlight_favorite (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,                                -- never given out again (test_ids)
    item_id     INTEGER NOT NULL UNIQUE REFERENCES item (id) ON DELETE CASCADE,  -- the highlight's `hl:<id>` item
    created_at  TEXT NOT NULL                                                     -- when you starred it: the Favorites list's order
);

-- An edited passage on Readwise is a delete and a create, a new item: the create carries when the highlight it
-- replaces was starred, and the new item gets it once Readwise has it (loam.reading_outbox). NULL: not a favorite.
ALTER TABLE reading_outbox ADD COLUMN favorited_at TEXT;
