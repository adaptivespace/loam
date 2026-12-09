-- One-click updates (loam.releases, ADR 0070): what Settings → About's button asked the host's watcher for, when the
-- watcher last looked and last took a request, and the status line its update.sh last pushed. One row.
CREATE TABLE release_update (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    asked        TEXT,  -- the version a click asked for, YYYY.MM.N, until `loam update-take` takes it; NULL: none waits
    asked_at     TEXT,  -- when, ISO-8601 UTC, ms
    heartbeat_at TEXT,  -- when the watcher last ran `loam update-take`; NULL: never
    taken_at     TEXT,  -- when it last took a request to run: About shows no button for an hour after
    status       TEXT,  -- the last line `loam update-status` stored, plain text
    status_at    TEXT   -- when
);

INSERT INTO release_update (id) VALUES (1);
