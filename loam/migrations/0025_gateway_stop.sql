-- The global stop (decided: it refuses, it doesn't hold; ADR 0009). While it's on, every agent's send is
-- refused (403 gateway_stopped) and no held draft can be sent; goals, the inbox and runs carry on. Only you flip it,
-- from your browser session. Each flip is a row, never changed or purged, and the newest says whether it's on (no
-- rows: off): the switch and its audit are one record, so they can't disagree, and a restart reads it back as it was.
CREATE TABLE gateway_stop (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,   -- never reused; the newest row is the switch's state
    at       TEXT NOT NULL,
    stopped  INTEGER NOT NULL CHECK (stopped IN (0, 1)),
    by_id    INTEGER NOT NULL                      -- who flipped it: a principal id, you (0), as in gateway_log
);
