# 0012 — Readwise Reader on the integration core, highlights written through

- **Context:** the Reader page has been a mockup. You keep your reading in Readwise Reader and want it in Titan: read there, and above all highlight there, with every highlight landing in Readwise by itself. Agents (the assistant's briefing) should read it too, never write to it.
- **Facing:**
  - **A large library:** 2,564 documents in the Inbox alone, mostly forwarded newsletters at 4–64 KB of HTML each, and 3,268 highlights.
  - **A tight rate limit,** shared with every other client of the token: 20 list calls a minute.
  - **An API that never shows a deletion.**
  - **Readwise is unforgiving about passages.** A highlight's passage must match the document's text character for character.
  - **The HTML is someone else's:** scripts, styles, tracking pixels.
- **What the live API answered** (2026-10-22, against the account, with every test highlight deleted again):
  - **Ids** are 26-character lowercase ULIDs.
  - **Listing:** `GET /api/v3/list/` lists newest *created* first; `pageCursor` is the last result's id, a keyset that doesn't expire. `updatedAfter` without other filters returns everything changed: documents in every location, highlights (`category: highlight`, a `parent_id`, `location: null`) and notes. A document's `updated_at` moves when its highlights change.
  - **Deletions:** a deleted item is never listed again.
  - **Passages:** whitespace is forgiving (extra, inner, leading and trailing spaces all pass); inline `<em>`/`<a>` inside a passage is fine; curly quotes made straight are refused (400 "Text not found in document"), and so is any passage across two paragraphs, however joined. *Superseded by a live check on 2026-10-23 (ADR 0014), with the test documents deleted again: `POST /api/v3/save/` with `parent_id` accepts a passage across blocks joined by one space or by a newline, and anchors it across them (`highlight_location` spans the blocks). That held from `<p>` to `<p>`, across divs, a nested table cell, a blockquote, list items, a `<br>` and three blocks. Joined with nothing, it is refused (400 "Text not found"). So a selection across paragraphs is one highlight, its blocks joined by a space.*
  - **Duplicates:** the same passage twice makes two highlights.
  - **Notes:** a highlight's note is `notes` on it; changing it adds a `note` document.
  - **Archive** (2026-10-23): `GET /api/v3/list/?location=archive` lists it, without `html_content` unless asked. The account's Archive holds 388 documents.
  - **Seen** (2026-10-23): `PATCH /api/v3/update/<id>/` with `{"seen": true}` answers 200 and sets the document's `first_opened_at` and `last_opened_at`. A document never opened has `first_opened_at` empty.
  - **Shortlist** (2026-10-23): `PATCH /api/v3/update/<id>/` with `{"location": "shortlist"}` answers 200, but the document is stored as `new`, whether it came from the Inbox or from Archive (the documented locations are `new`, `later`, `archive` and `feed`). So Undo of archiving a Shortlist document returns it to the Inbox, and Titan says so.
- **We decided for:**
  - **A `readwise` kind on the integration contract (ADR 0003),** not the Readwise CLI:
    - The CLI wraps Readwise's MCP server and discovers its commands at runtime. In Titan it would need Node; in a runner, Readwise egress and the token (ADR 0004).
    - Titan's backend calls the REST API with the token from `/Titan/integrations` (`READWISE_TOKEN`, `scripts/readwise-token.sh`).
    - Agents reach your reading only through Titan.
  - **One source, "Reader library",** whose items are keyed by prefix:
    - `doc:<id>`: a document's details;
    - `text:<id>`: its HTML, sanitised (`loam/integrations/html.py`, nh3: structure, text and http/https/mailto links; no script, style, class, id, event handler, image, media, frame, form or SVG);
    - `hl:<id>`: a highlight.

    The text is kept apart, so a list never reads it and a change of reading progress doesn't rewrite it. The library is Inbox, Later and Shortlist. Highlights of every document are kept, so a document back from Archive has them again.

    *Superseded in part later: Archive's documents are synced too, as `doc:` only, never `text:`, so a search finds them. No list shows them (*the Highlights tab does, those with highlights; Highlights' By document list, `#/highlights` (ADR 0035)*); one opened has its text fetched then, as a library document's before the fill, until the delta sees it change or the next sweep passes it. Feed still isn't synced.*
  - **A delta sync in short runs.** Each run makes at most 6 list calls in 20 s, so the run lock seldom keeps a write waiting. In order:
    1. the delta since the last one, with text, which also notices a document leaving the library; *an archived one keeps its details and drops its text, and one back from Archive gets its text from the delta itself;*
    2. the first sync: the library's details at 100 a page, then every highlight;
    3. the text fill: each location newest first, 20 a page, until every document has its text, the last days' first; *then Archive's details, at 100 a page, last: however big Archive is, the delta and the library's text don't wait for it (a cursor from before lists them once);*
    4. once a day, a sweep: the library and the highlights listed in full. What it leaves out is deleted (`PullResult.keep_only`), behind the empty-snapshot guard. *It lists Archive too, so Archive's details aren't swept away and its deletions still go. Its deletions wait for the first delta of the next run, and every delta from the sweep's start to then adds what it lists to the sweep's listing: a document that moves during the sweep into a location it has already listed isn't deleted. Before, it was: its goal links went with it, and the next run's delta brought it back as a new item, with a new id, so its share links had ended.*

    A pull with passes left is `behind`, and the next run comes in a minute. That is about 6 calls a minute: for this library (about 26 pages of details, 33 of highlights, 128 of text) a first sync of about forty minutes, with room under the limit for everything else. A delta starts 5 minutes before the last one did, because Reader lists by creation, not by change.
  - **A document opened before the fill reached it** is fetched then, on its own (`GET /list/?id=`), and kept.
  - **Writes go through to Reader first,** as calendar writes do, under the run lock:
    - a highlight: `POST /api/v3/save/` with `parent_id`;
    - its note: `PATCH /api/v3/update/<id>/`;
    - deleting it: `DELETE /api/v3/delete/<id>/`;
    - moving a document to Later or Archive: `PATCH` with `location`. Archive removes it and its text from Titan. *Superseded later: Archive drops its text and keeps its details.*
    - *,* marking a document read when you open it: `PATCH` with `seen: true`, only while its `first_opened_at` is empty, decided again under the lock, so two opens at once send it once. Every open asks; with `first_opened_at` set the answer comes at once, without the lock, and so does one on a read-only library. It stays written through, not one of the highlight outbox's changes (ADR 0014): the outbox's job takes the same run lock, so the two take turns, the open waiting at most `WRITE_WAIT`, and neither holds the lock while waiting for the other. It is the one write that can't fail you: when Readwise can't be told (a read-only library, a sync holding the run lock past the wait, Readwise down or refusing), Titan keeps its own mark, `opened_in_titan`, beside Reader's, the article opens either way, and the next open tries `seen` again. A sync leaves that mark until Reader's copy of the document changes (the content hash is unchanged until then). Only its failures are logged (a busy lock too): a success comes with every first open and would push the sync history out of the log (`perform_write(quiet=True)`). A cursor from before has its daily sweep at once, which lists every document's details with `first_opened_at`; until then a document goes by its reading progress, as before.

    Before asking Readwise, Titan sends the passage with its whitespace collapsed and nothing else changed. It refuses, without a call, a passage that isn't in the text it holds (`422 not_in_text`; each block break, a table cell's and a `<br>` too, read as a space, as the page joins them) and a passage already highlighted in that document (`409 duplicate`). A passage Readwise still refuses answers `422 remote_refused` (`core.Refused`). Readwise down answers `502`, naming the wait after a 429. Nothing is kept on a failure.
  - **The core grew three small parts for this, kind-neutral:**
    - `PullResult.keep_only` and `PullResult.behind`;
    - `Written.removed`;
    - `core.Refused`, with `RetryableError.retry_after`.

    It also keeps calendar ways (writers and mentions, linked goals' times, the legend, time-blocks) to event kinds.
- **And neglected:**
  - **The Readwise CLI or MCP server inside Titan or the runner** (above).
  - **Every document's text before anything else:** the page would wait for the slowest part. The text fill gets there anyway, newest first.
  - **The adapter keeping every id in its cursor to notice deletions:** a daily sweep and a core listing do it instead.
  - **Retrying a refused passage with variants** (straightened quotes, other whitespace): Readwise wants it as written, and the browser has it as written.
  - **An outbox for writes while Readwise is down** (ADR 0003). *Superseded by ADR 0014: highlights, their notes and deletes are kept in Titan at once and sent by an outbox; moving a document stays written through.*
  - **Images through a proxy:** more code, and newsletters' pixels would phone home. *Superseded by ADR 0013: Titan now fetches and serves its own copies, from public addresses only, without known open-tracking pixels.*
  - **Syncing reading progress and "seen" back to Reader.** *Superseded in part later: opening a document in Titan marks it seen; reading progress still isn't written.*
- **To achieve:**
  - A highlight made in Titan is in Reader at once, and in Readwise when Reader passes it on.
  - Your documents are in Titan within minutes of connecting, their highlights within a quarter of an hour, and every document's text within about forty minutes.
  - Nothing from an article can run, load or style anything in Titan.
- **Accepting that:**
  - **Deletions lag:** a highlight or document deleted in Reader stays in Titan for up to a day, until the sweep.
  - **A lost answer can duplicate:** a create whose answer is lost and then retried makes a second highlight in Readwise. Titan's duplicate check only knows what it holds. *Superseded by ADR 0014: a create sent before is retried only after a list finds nothing it made.*
  - **The rate limit is shared** with the token's other clients (the `daily-briefing` skill's own Reader calls). A burst there makes a run stop early, with a warning saying when to try again.
  - **Archive costs calls**: its details at 100 a call in the first sync and again in every daily sweep. A 10,000-document Archive is about 100 calls, about 17 runs a minute apart; this one's 388 are 4.
  - **Archive decides the sweep's guard**: `keep_only` holds back a listing that drops more than half of what's stored, per prefix, and `doc:` now holds Archive too. With an Archive larger than the library, a library emptied in Reader drops less than half of `doc:` and goes at the first sweep, not the second. A listing that comes back empty is still held.
  - **The text costs space:** stored HTML grows the database and its backups with the library: sanitised, it is smaller than Reader's, but a few thousand newsletters add up.
  - **Only one Readwise integration:** a second one would hold the library twice, so it's refused.

Status: superseded later (Readwise removed from Titan, 2026-11-11); accepted; the core, the connector and owner routes, the Reader page, agents' read-only `reading` scope in the last slice. Superseded in part by ADR 0025: the Reader's library is Titan's own; a `readwise` library is the Reader's only until it's detached, and the `readwise` kind is the importer.

**Amendment (2026-11-03): no Later, no Shortlist.** Titan's Reader has the Inbox and Archive only: a document is in one, or deleted. The sync still lists Reader's Inbox, Later and Shortlist, and keeps a document from any of them in Titan's Inbox (`location` `new`, `readwise._document`). Titan moves a document to `new` or `archive` only, so it never writes `later` or `shortlist` to Readwise: Undo of Archive sends `new`, and a document from Reader's Later comes back to Reader's Inbox. Shortlist went with Later: it existed only so that Undo could put a Readwise document back, and Readwise kept that move in the Inbox anyway. Migration 0065 moved the documents already in either to the Inbox.

**Amendment (2026-11-11): superseded, Readwise removed.** The owner cancelled Readwise on 2026-11-07, after the
detach and the import of its books, and decided to remove Readwise from Titan: the `readwise` kind, its
sync, its writes and its token are gone. What it brought stays, keyed and shaped as above (`doc:`, `text:`, `hl:` with
Reader's ids and fields), as items of Titan's own library (ADR 0025). Migration 82 removes an emptied `readwise`
integration, and stops before changing anything while one still holds a library. This ADR is the record of how that
data came to be.
