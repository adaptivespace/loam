# Design rules

The few rules the code keeps everywhere and no single decision record in [`adr/`](adr) owns. Code, tests and ADRs cite them as `docs/DESIGN.md`. A rule here changes only with an ADR that says so.

## One process, one SQLite file

loam is one Python process with a single uvicorn worker, and its database is one SQLite file (WAL mode, foreign keys on), migrated at startup ([ADR 0037](adr/0037-migrations-tracked-by-name.md)). The files it refers to sit beside it in the data folder: attachments ([ADR 0005](adr/0005-attachments-on-disk.md)), the Reader's images, an integration's own folder. Each request and each sync opens its own connection; writes are short transactions. A connection waits 5 s for another's write lock (`db.BUSY_TIMEOUT_MS`); past that, a request answers `503 busy` with `Retry-After`, in loam's error shape, never a 500 (`loam.http.busy_answer`). loam doesn't retry it itself: the client sends it again, and the log names the route of each one. A route may write more than once, or to a remote before its own rows, so the request may have landed in part: a retry is safe with the same `id` where the route takes one; a create without an `id` may then be made twice. No Redis, no queue, no second service for the app's own state.

Because there is one process, state held in memory is enough where it's used: the account being set up (its setup link's token is in the database, so `loam setup-link` can replace it, ADR 0050), an integration's run lock, the share links' rate limit. A second worker or replica would each keep its own; that upgrade moves them into the database first.

## Ids are never reused

An identifier, once handed out, stays unique forever, after its row is deleted too: a new row must never inherit a deleted one's edits, tokens, memories, links or authorship.

- A table's key is a ULID or `INTEGER PRIMARY KEY AUTOINCREMENT`. A plain `INTEGER PRIMARY KEY` hands the highest id out again once that row is deleted. Only single-row tables (the owner, the instance's settings) and a table keyed by another table's id keep a plain key.
- A migration that rebuilds a table (SQLite can't change a `CHECK`) keeps its ids and its sequence.
- A contact's id, which a client may send to make a retry safe, outlives the contact: a deleted contact's id stays as a tombstone and a merged one's as an alias (`contact_alias`, ADR 0065), so a create with it is `409 gone`, never a new row under it.
- The same holds for other names that identify something: a Desk code stays taken after its spark is deleted, and a migration keeps its name and number once it has shipped (ADR 0037).

`tests/test_ids.py` fails for any table with a reusable integer key.

## Authorship is a principal id

Who did something is stored as a principal id, never as a name: `0` is the owner, a positive id is that agent, and a negative id is a sync, minus its integration's id. Answers resolve ids to today's names (`agents.names`), so a rename shows everywhere at once and a deleted agent's work stays its own.
