# 0014 — An outbox for Readwise highlights

- **Context:** a highlight made in Titan goes through to Readwise while the browser waits (ADR 0012). If Readwise is down, rate-limited or the run lock is busy, the highlight fails and nothing is kept. You want a highlight saved in Titan at once and sent to Readwise in the background.
- **Facing:**
  - **No idempotency key:** the same passage sent twice makes two highlights in Readwise. A create whose answer was lost can't simply be sent again.
  - **A rate limit per token,** shared with the token's other clients: 50 saves or updates a minute, 20 deletes, 20 lists. A 429 says how long to wait in `Retry-After`.
  - **A sync that mustn't undo a write:** a pull that read Readwise before a write must not store its older copy after it.
  - **Restarts:** Titan restarts with every deploy; what's waiting must survive.
- **We decided for:**
  - **An outbox for the `readwise` kind's highlights only,** reversing ADR 0003's "no outbox" there. Calendars and every other kind stay written through. Moving a document to Later or Archive stays written through too: it changes what the list shows, and Readwise being down is rare enough there.

    *Deleting a document goes through the outbox too, as a highlight's delete does: Reader's document delete (`DELETE /api/v3/delete/<id>/`, which takes its highlights and their notes: reader_api, checked 2026-10-31; 20 deletes a minute, the highlights' limit) is an entry of its own, `delete_document`, one per document (migration 52 rebuilds the table for the new action, ids and sequence kept). The document leaves Titan at once: while the delete waits, the document, its text and its highlights are hidden everywhere Titan reads them (the Reader, search, share links, the briefing, agents), though Titan keeps them, so a sync that still finds the document in Readwise doesn't bring it back. Its share links are deleted at once. The document's other entries wait behind the delete (sent first, they'd be wasted). Once Readwise has it (a 404 counts: gone already), the document and every item of it go, with the entries that waited and the cached images only it had; a sync after it can't bring it back, since Readwise lists a deleted item never again. A delete Readwise refuses (a 4xx other than its auth and rate-limit answers) is `failed`: the document shows again, with why, and the Reader offers Retry (the delete again, the same entry) and Discard (the document stays, its images too, and what waited behind the delete goes). A delete on its way can't be discarded: `409 sending`, as a create's passage on its way. Its share links stay ended. Moving a document stays written through.*
  - **`reading_outbox`** (migration 31), ids `AUTOINCREMENT`, never reused. One entry per highlight change: `create` (passage and note), `update` (a note) or `delete`, with the Readwise id once there is one. An entry is `pending` or `failed` (with the reason); once Readwise has it, the entry goes and the highlight is an item like any synced one: `synced`.
  - **At most one entry per highlight,** because changes fold into the one waiting:
    - a note on a highlight not yet created goes into its create; a note on one with a note change waiting replaces that note;
    - deleting a highlight not yet created removes its create: Readwise is never asked;
    - deleting one with a note change waiting turns that change into the delete.

    *A highlight's passage can be edited. Readwise can't change one, so an edit is a delete and a create, written in one transaction, the delete first (a note change waiting folds into it), the create carrying the note and the tags (Readwise's save takes a highlight's `tags`: reader_api, CREATE) and naming the highlight it `replaces`, with that one's passage and offset, so it shows where that one was. A second edit finding the delete there already (another tab) is refused. While the delete hasn't been sent (a delete now records `sent_at` as it goes, as a create does) or was refused, editing the passage back drops both, and the old highlight is back with its id (Undo); a note changed meanwhile then waits as a note change. Once the delete may have gone, the passage back is another create, with a new id: a deleted one is never brought back under its old id. A create Readwise refuses once the delete went leaves Readwise with neither: Discard then makes the old passage again, with its note and tags (a new id), rather than losing both. Titan's own library edits a passage in place (ADR 0025).*

    So "in order per highlight" holds by construction, and the outbox is worked oldest first. A unique index on the Readwise id enforces it, and each of your changes looks up its entry and writes in one transaction, so a send finishing meanwhile can't swallow it.
  - **The page shows Titan's view:** a document's highlights are Readwise's with the outbox applied. A create waiting shows as a highlight (`pending`, no Readwise id yet), a note change waiting shows its note, a delete waiting hides it. A refused one shows `failed` with the reason, with Retry and Discard. The page asks again while something is pending: every 3 s at first, then every 30 s, not while hidden; an answer a change of yours overtook is dropped.
  - **A change by an entry that's gone:** a create can land before the page hears so. Its entry then answers 404, and the page looks again and sends the note or the delete to the highlight with the same passage (one per document: Titan refuses a second). What the page keeps about a highlight (a note being written) is keyed by its passage, so it stays when the highlight gets its Readwise id.
  - **The scheduler works the outbox under the integration's run lock, between syncs:** a job of its own (`trigger` `outbox`), not part of a sync run, so it has its own waits and doesn't wait for the sync's interval. A pull and a write never overlap, so a pull can't apply an older copy over a write, and your writes no longer take the lock at all: no `409 busy`. A job starts:
    - at once when you make a change (if the scheduler can't be reached then, the change is kept and the tick sends it);
    - when the wait is over (an in-memory timer);
    - at the scheduler's tick, which also picks up what waited across a restart, or a wake-up that was lost.

    A job sends at most 20 changes in at most 20 s.
  - **Waiting:**
    - the outbox works its oldest entry first and stops at the first that Readwise can't take now;
    - one wait per integration (`reading_outbox_wait`), since the rate limit is the token's: a note, a retry or a discard can't cut it short;
    - a 429 waits its `Retry-After`, at least 5 s; anything else retryable (down, 5xx, a timeout) waits 5 s, doubling up to 15 minutes;
    - the sync log gets the first failure in a row and the recovery, not every try;
    - a 401 (or a missing token) stops the outbox and marks the integration as needing attention, as a sync does. Sync now, once it succeeds, starts it again.

    Titan doesn't count its own calls: the limit is shared with clients Titan can't see, so the 429 is the authority.
  - **No duplicate on retry:** before a create is first sent, the entry records when (`sent_at`, committed first, so a restart mid-send counts too). A create sent before is retried only after looking for what it made:
    - first among the highlights the sync already brought (no call, and the page doesn't show it twice);
    - then one list call: `updatedAfter` five minutes before the first send with `category=highlight` (checked live on 2026-10-23: the filter holds with `updatedAfter`);
    - a highlight on the same document whose passage, whitespace collapsed, is the one sent, and that you're not deleting, is adopted as this one;
    - its note is sent as a change if it differs;
    - only when none is found is the create sent again.
  - **Refusals:**
    - a passage Readwise refuses (400) is `failed`: "Readwise couldn't find this passage…";
    - a note it refuses is `failed`: "Readwise refused the note";
    - a document deleted in Readwise (404) drops the document and its create, with a warning in the sync log;
    - a highlight deleted in Readwise drops its waiting note change.

    Retry sends it again, and Discard drops the entry: a discarded change leaves Readwise's version. A refused change whose document then leaves Titan (to Feed, or deleted) can't be shown any more; the daily purge drops it, with a line in the sync log, which says when a dropped delete leaves its highlight in Readwise.
  - **One entry per highlight, no groups.** An earlier change sends a selection across paragraphs as one Readwise highlight, its passage joined by a space. A live check on 2026-10-23 found Readwise now accepts that (joined by a space or a newline; joined with nothing it's refused), anchored across the blocks, which supersedes ADR 0012's "Passages" note. Undo is a delete like any other: a create still waiting is cancelled, and Readwise is never asked. So the outbox never needs a group of highlights, and the issue's acceptance criterion about a refused member of a group of three is dropped, not deferred.
  - **Every send is logged** in the integration's sync log as a write (`trigger` `write`), as before.
  - **Agents** see a highlight's `state`, not the outbox's workings (`error`, `outbox_id`).
- **And neglected:**
  - **Keeping it written through** (ADR 0003, 0012): a highlight would still fail when Readwise is down or busy, and the browser would still wait.
  - **An outbox in the core for every kind:** calendars write through with ETags, and the remote wins; an outbox there would need a conflict story nobody asked for.
  - **Pending highlights as `item` rows with a temporary key:** the next pull brings the Readwise id under another key, so the store would hold the highlight twice until the outbox caught up. A pending highlight is the outbox entry instead.
  - **Keeping `synced` entries:** the item is the synced highlight; a second copy would only have to be kept equal to it.
  - **A client-side rate limiter:** it can't see the token's other clients, and the 429 already tells Titan when.
  - **Highlighting offline in the browser**: the server-side outbox comes first.
  - **Groups across paragraphs** (above).
- **To achieve:**
  - A highlight shows and is painted the moment you make it, whatever Readwise is doing.
  - Each reaches Readwise exactly once, in the order you made them, across outages, rate limits, lost answers and restarts.
  - A passage Readwise refuses stays visible in Titan, with the reason and a way out.
- **Accepting that:**
  - **Cancelling a create already sent:** if you delete a pending highlight whose earlier send may have landed (its answer was lost), Readwise may keep it, and the next sync shows it again for you to delete. A send that lands while you delete is deleted in Readwise for you.
  - **The adopt check reads one page:** up to 100 highlights changed since the first send, newest created first. A retry after more than 100 highlights changed in Readwise since could miss the one it made and create a second. The cap is the list call's page; a second page is the upgrade if it ever happens.
  - **The same passage made in Reader** within the window is adopted as Titan's: one highlight in Readwise, which is what you wanted.
  - **Your agents** see a pending highlight in a document's highlights, without a Readwise id; the list of all highlights (`GET /reading/highlights` without a document) is what Readwise holds.
  - **A run lock held by a sync** delays the outbox until the sync ends, at most the run's 20 s budget plus a tick. So does a lost wake-up (the scheduler unreachable when you made the change, or a timer that fired while a sync held the lock): the next tick, within 30 s.

Status: superseded later (Readwise removed from Titan, 2026-11-11); accepted; built; deleting a document through it. Reverses ADR 0003's "no outbox" and ADR 0012's "Writes go through to Reader first" for highlights only.

**Amendment (2026-11-11): superseded, the outbox removed.** With Readwise gone from Titan, a highlight made or edited
in Titan is simply kept, with its id: there is no `pending`, `synced` or `failed` state, no `outbox_id`, no
`/reading/outbox` route and no outbox job. The outbox was only a `readwise` library's, and the detach refused
while anything waited in it, then emptied it, so a detached instance has nothing there. Migration 82 stops before
changing anything while the outbox holds a row; it keeps `reading_outbox` and `reading_outbox_wait`, empty, so a
rollback to the release before it, which reads them at every start and tick, still runs. Migration 92 drops them,
once a release without the Readwise outbox is `loam:previous`.
