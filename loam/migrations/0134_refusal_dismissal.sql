-- A write refused for a level that you dismissed in your Inbox's Problems (loam.refusals): gone from the list in
-- every browser and on every device, as nothing else there is per browser.
--
-- A refusal isn't a row of its own: it's a row of the log loam wrote it to, the gateway's audit (`gateway`, gateway_log)
-- or a vault's log (`vault`, integration_log), so a dismissal names that log and that row's id, which is never reused
-- (both are AUTOINCREMENT). No foreign key: either log forgets its rows on its own schedule, and the dismissal goes with
-- the daily purge once no refusal it hides is listed any more (refusals.purge). Ids are never reused (AUTOINCREMENT).

CREATE TABLE refusal_dismissal (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    log           TEXT NOT NULL CHECK (log IN ('gateway', 'vault')),
    log_id        INTEGER NOT NULL,
    dismissed_at  TEXT NOT NULL,
    UNIQUE (log, log_id)
);
