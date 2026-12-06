# 0029 — Feeds: an integration whose sources are feeds, fetched politely, each entry once

- **Context:** RSS and Atom feeds as a way into Titan's own library, the third after the Reader's inbox (ADR 0027) and Save (ADR 0028), and what Readwise Reader's feeds did before Titan leaves it. Feeds are managed in Settings → Reader → Feeds, by you only, and their entries land in the Inbox with everything else (decided, 2026-10-31).
- **Facing:**
  - **Hundreds of feeds, each its own schedule and health,** without a table of settings, a scheduler and a log written again.
  - **A feed is someone else's XML** (entity expansion, external entities) and someone else's server, which may be slow, rate-limited, gone, or moved to an address Titan must not reach.
  - **Never twice:** a refetched feed, an edited entry, a document you deleted.
  - **A feed's whole history** on subscribing would flood the Inbox.
- **We decided for:**
  - **One `reader-feeds` integration kind, each feed a source of it**, as calendars are sources of an account (ADR 0003): its address the source's `remote_id`, your name for it the source's `name`, on or off its `visible`, its validators (`ETag`, `Last-Modified`) its `http_validator`, and the rest of its state (health, last error, failures, last fetch, next due, its period, documents brought in) its `cursor`, as JSON. At most one integration (`single`), set in Settings → Reader (`page`): never in Settings → Sources, never a channel (no `channel`, `send` or `fetch_body`), no items of its own. The engine schedules it every 15 minutes and hands its run to `loam.reader_feeds.run` (`own_run`), which fetches only the feeds that are on and due.
  - **A ledger, `reader_feed_entry`** (migration 53): each entry a feed brought, keyed by its feed's source id and the sha256 of its guid or Atom id, else its link, with the document it became, or none when it was older than the latest 10 at subscribing. Removing a feed removes its ledger (cascade); its documents stay. A document's `feed_id` (a key of Titan's own, kept through every write, never read from Readwise's fields: `library.OWN`) marks it in the list and filters it (`GET /reading/documents?feed=`).
  - **Fetching by ADR 0028's guarded GET,** with `Accept` for feeds, a 5 MB cap and Titan's own User-Agent; a conditional GET; due hourly while the feed's newest entry is under two days old (or it gives no times), every 4 hours under two weeks, else every 12 hours (a 304 keeps the last period). A failure backs off an hour, doubling, at most a day, and waits at least a 429 or 503's `Retry-After` (capped at 6 hours, `core.wait_s`); an address Titan doesn't fetch stops the feed (`needs_attention`) until you switch it off and on. Within a run, a 60-second budget; what's left is due at once, and the validators are saved only once every new entry is in, so a 304 never hides an entry a run didn't reach. **One feed's failure is that feed's alone:** anything a feed makes go wrong (a bug, markup nested past Python's recursion) fails it and backs it off, and the run goes on to the next.
  - **defusedxml's ElementTree** for parsing (pure Python, small, a dependency of nothing else here), refusing entity declarations, external entities and external DTDs, and a feed nested too deeply to walk; RSS 2.0 and 0.9x, RSS 1.0 (RDF) and Atom 1.0, with `content:encoded` and Dublin Core, read by about 150 lines of Titan's own. Chosen over feedparser (larger, its own sanitiser and date guessing we don't need, and XML safety by expat's defaults rather than refusal).
  - **An entry's text:** its full content when the feed carries it; else the linked page's main text, read as Save reads a page; else its summary. Always sanitised by the library, the inbox's tag cap first. An entry whose link is a document in the library already (a page you saved, a feed you removed and follow again) makes no other: its ledger row names that document. Its site is the feed's name, its category `rss`, its `saved_at` the moment it came in (so it's at the top of the Inbox), oldest first within a fetch.
  - **On subscribing, the latest 10** (by their times when every entry has one, else the feed's order); the rest go into the ledger with no document. A site's address finds its feed by `<link rel="alternate">`, or offers a choice when there are several. OPML import and export (other readers' format) in Settings, both parsed and written by the standard library and defusedxml.
  - **While a Readwise library is the Reader's**, nothing is fetched or stored, and the log says so once (each feed's `waiting`), as the inbox does.
- **And neglected:**
  - **A table of feeds of its own:** the secret-free settings, health, sync log and schedule are what an integration's sources already are.
  - **WebSub push, JSON Feed, podcasts and enclosures, feeds behind a login, agents subscribing:** non-goals; each can follow.
  - **A Feeds tab in the Reader:** decided against; the feed's name on each document and the filter keep them apart when wanted.
  - **Pruning the ledger:** a few dozen rows per feed per month; it's what keeps a deleted document from coming back.
- **To achieve:** a feed's new entries in the Reader within about an hour, each once, sanitised, from a fetch that a feed's server can't turn against Titan or its network, and that asks each feed no more often than it posts.
- **Accepting that:**
  - **Subscribing fetches the feed twice:** once to find and name it, once in its first run.
  - **A feed that reissues its entries with new guids** brings them again; one with neither guid nor link is known by its title and time.
  - **A summary-only entry costs a page fetch,** within the run's budget.
  - **The ledger grows with every entry,** for as long as you follow the feed.

Status: accepted; implemented.

**Amendment (2026-11-11):** feeds no longer wait for a detach (`waiting`); a feed's stored state keeps the old key, and
Titan ignores it.
