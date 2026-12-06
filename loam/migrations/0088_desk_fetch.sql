-- A web beat's fetches (ADR 0041): every page loam tried to fetch for a Desk editor (read_web_page, publish_edition),
-- counted before it's tried, so a refused or failed one counts too, and kept when the publish fails (the page and the
-- document go, the count stays). `day` is loam's today, in its timezone, whatever the page's date: the per-beat daily
-- cap (loam.desk.WEB_FETCHES) bounds attempts. `url` is what the editor gave, for looking back at what it made loam
-- reach. `page_json`: loam's copy of the page fetched, its extraction only (loam.integrations.html.Page, what
-- reader_save.keep saves from, never the raw page), so a preview and the publish after it, or a publish retried, cost
-- one fetch; NULL for one that failed, and from the next day on, when it's no use.
CREATE TABLE desk_fetch (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    beat_id INTEGER NOT NULL REFERENCES desk_beat (id),
    day TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT NOT NULL,
    page_json TEXT
);
CREATE INDEX desk_fetch_beat_day ON desk_fetch (beat_id, day);
