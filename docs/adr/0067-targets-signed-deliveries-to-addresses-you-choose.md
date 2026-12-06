# 0067 — Targets: signed deliveries to an address you choose, written with the change, sent by the scheduler

- **Context:** the second half ("out"). Tools people already automate with (Home Assistant, n8n, Zapier, IFTTT, a script) should hear from loam when something happens, without an integration each. loam had no events and no outbound call to an address the owner chooses: the only one it ever made (n8n's) carried no data and is gone (ADR 0004). The first half (a `webhook` kind whose push token adds to your Inbox) is ADR 0034's amendment. Decided with the owner: the events and their data; a per-target "This is on my own network" switch; a fresh code for every change of where data goes; no overlap when a secret is replaced; Settings → Sources only, not Setup's checklist.
- **Facing:**
  - **A change and its event agree:** a rolled-back change sends nothing, and a crash loses nothing.
  - **No request waits on someone else's server.**
  - **A receiver can check it's loam,** with an existing library.
  - **loam is no way into your network:** never loam itself, its own Docker networks or the cloud's metadata, whatever a name resolves to; your home network only when you say so.
  - **The address is a secret** (Home Assistant's webhook id is in it), and so is the signing secret.
  - **The minimum leaves loam.**
  - **Simple for people who aren't technical,** and as small as the rules allow: reuse what's there.
- **We decided for:**
  - **A target** is a row of its own (`webhook_target`, migration 136, `loam/targets.py`), not an integration: it syncs nothing, so the integration machinery (kinds, sources, the sync log) would be carried unused. Settings → Sources lists targets under the sources, owner-only under `/ui/api/targets` (never `/api/v1`: no agent sees, makes or changes one).
  - **Events:** `goal.done` (a goal or an occurrence marked done, by you or an agent, by hand or by its last step: `goals._done`), `briefing.sent` (`briefing.send`, once the gateway sent it), `run.finished` (`runs.end`, and the three places loam stops a run: its agent paused or deleted, `agents._end_runs`; its chat stopped, `chat._fail_run`; its chat deleted, `chat.delete`; one helper, `targets.run_finished`), and `ping` for Send a test. Every chat reply is a run, so `run.finished` comes once per chat turn. The data is ids, a goal's title, horizon and done date, a briefing's date, an agent's name and a run's outcome (`ok` or `failed`, as its runner said, or `stopped`). A `#private` goal's event has no title (ADR 0066's marker). Never notes, comments, a run's summary or reply, a message's text, or anything from the Reader.
  - **Delivery rows, in the change's write:** `targets.record` inserts one `webhook_delivery` per enabled target that takes the event, inside the caller's `db.write` (asserted), with its body (the Standard Webhooks shape: `type`, `timestamp`, `data`) and a ULID `msg_id`. The scheduler's tick starts one pass (`targets.deliver`) unless one is running: due deliveries of enabled targets, oldest first, up to 50, one at a time, each outcome written before the next. A paused target's deliveries wait; a deleted target's go with it.
  - **At least once:** a delivery stays pending until its outcome is written, so a crash or a stop mid-send sends it again with the same `webhook-id`. Receivers deduplicate on it; order isn't guaranteed.
  - **Signing: Standard Webhooks.** `webhook-id` (the row's ULID, the same on every try), `webhook-timestamp` (the try's, in seconds) and `webhook-signature: v1,<base64 HMAC-SHA256 of id.timestamp.body>`. The secret is `whsec_` and 32 random bytes in base64, made by loam, shown once when made or replaced. A new secret replaces the old at once, for pending deliveries too: no overlap window (staff-engineer: the spec allows sending two signatures for a while, if one is ever needed). Verified in pytest against the spec's reference check, written independently in the test; no runtime dependency.
  - **Retries:** a network error, a timeout, 408, 429 and 5xx are tried again after 1 min, 5 min, 30 min, 2 h, 6 h and 12 h, each ±10 %; a 429's `Retry-After` is honoured when it's longer, up to 12 h. Any other answer that isn't 2xx, a 3xx included, an address loam refuses, or the seventh try failing drops the delivery, and the target **needs attention**, with why in plain words, until a delivery goes through or its address or switch changes.
  - **One try:** 10 s in all, connecting included. Redirects are never followed. The status is all loam takes from the answer: it reads none of the body (the issue allowed up to 1 KB), so none is stored or shown. A delivery done keeps no body, only its status, tries, last HTTP status and times, for 30 days (the daily purge).
  - **Which addresses (`targets.refusal`):** every try goes through `reading_images._pinned`, extended by two keyword arguments with today's behaviour as their defaults: `refuse` (why an address isn't one this caller calls) and `ports` (any, for a target: Home Assistant listens on 8123). So loam resolves the name, checks every address, connects to a checked one with the real name as Host and TLS SNI, without proxy or cookies.
    - **Never, whatever the switch:** loopback, link-local (`169.254.0.0/16` with the cloud's metadata, `fe80::/10`), unspecified, multicast, the metadata addresses inside the private ranges below (AWS's `fd00:ec2::254`, Alibaba's `100.100.100.200`), and every network loam's container is attached to, read from the kernel's routes at each try (`/proc/net/route`, `/proc/net/ipv6_route`: each route with no gateway, the default route aside), so a network joined later counts at once. An IPv4-mapped IPv6 address is judged as its IPv4.
    - **By default:** https, and public addresses (`reading_images.public`).
    - **"This is on my own network" on:** also `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10` (Tailscale) and `fc00::/7`, and plain http to them. Plain http to a public address is refused, switch or not; saving an `http://` address without the switch is a 422.
  - **Write-only:** the address and the secret are sealed with loam's store's cipher (ADR 0061) under labels of their own (`webhook_target <id> url`, `… secret`), which no stored secret's name can be, and opened only to send. Answers, logs, `last_error` and the audit name the host only. Both are added to the scrub set when saved and when opened.
  - **The fresh code (ADR 0061's gate):** adding a target, a new address, a change of its switch or its events, and a new secret each need one, in the gate's order (the body, the lockout, `code_required`, `invalid_code`), worked out again and claimed in the write, audited in `destination_log` under loam's own id with the host as its name and `targets.<id>.<field>` as fields. A new address always counts as a change: comparing it with the saved one would tell a stolen session whether its guess was right. A name, pausing and deleting need none.
  - **Send a test** (`POST /ui/api/targets/test`): a `ping` with empty data, to an address before it's saved (signed with a throwaway secret) or to a saved target (with its own), answered in plain words. It never takes the switch from the request, which takes the code: an address not saved yet is tested as without it (public, https), a saved target only with its saved address and switch; Settings says "Save it first, then send a test." otherwise. 10 a minute per session (`share.Limiter`). Answers: "Home Assistant answered 404: check the address.", "192.168.1.20 is on a private network. If it's on your own network, switch that on.", "infisical is an address loam never calls (loam itself, its own network or the cloud's metadata).", and one each for a redirect, a problem on its side, no connection and no answer in time.
- **And neglected:**
  - **A target as an integration kind:** health and the badge for free, but sources, syncs and the sync log carried for nothing, and `webhook` is the first half's kind.
  - **Sending at once, in the request:** the request waits on someone else's server, and a crash between the commit and the send loses the event.
  - **A SQL trigger on `goal.done_date`:** every path at once, but the delivery's ULID and payload belong to Python, and a trigger can't see `#private` or an occurrence's title.
  - **Reading up to 1 KB of the answer:** nothing loam does needs it.
  - **The code for Send a test:** two codes 30 s apart to add a target, or a test that spends the code. A test sends no data and reaches only what a target may.
  - **Following redirects, or keeping the answer:** both would let the receiving side steer loam or put its text in loam.
  - **A list of loam's Docker networks in configuration:** wrong as soon as a network is added; the kernel knows.
- **To achieve:** another tool hears of a goal done, a briefing sent or a run ended within the scheduler's tick, signed so it can check, retried when it's down; loam never calls its own neighbours or the metadata service; nothing of yours that isn't the minimum leaves, and nothing of the address or the secret is shown again.
- **Accepting that:**
  - **The first try waits for the next tick,** up to 30 s.
  - **Deliveries go one at a time:** a target that's down takes up to 10 s of each pass per due delivery, so many at once delay the others' by minutes, not more (50 a pass).
  - **Send a test needs no code:** a session alone can have loam post a ping, with no data, to a public https address, or to a saved target's own address, and learn its HTTP status, 10 times a minute: as the Reader's Save a web page has loam fetch a public page. It never reaches your own network but where a target saved with the code already does, so a stolen session can't probe it.
  - **A target on your own network is tested only once it's saved,** with the code.
  - **A target paused for 30 days loses what waited:** the purge takes deliveries by age.
  - **A delivery whose target was paused and resumed** may arrive hours late, with its original timestamp in the body.
  - **"Needs attention" shows on Settings → Sources' list of targets only,** not in the sidebar's badge, which counts integrations.
  - **`LOAM_TOTP_KEY` replaced:** a target's sealed address can't be opened; its deliveries are dropped with "Save the address again", and so it needs attention.

Status: accepted; implemented in the second pull request. Amended later (below).

**Amendment (PR 1 of 2, 2026-12-05): one event per target, filters, and no `briefing.sent`.**

- **Context:** a target could take any mix of the three events, and every occurrence of each. The owner wants only what matters sent (only the goals tagged `home`, only one agent's failed runs), and decided: `briefing.sent` goes (it adds nothing), each target takes one event, chosen when it's added, and filters choose which of its occurrences go.
- **Facing:** the minimum leaves loam; a change and its event still agree; every change of what a target receives is a trust boundary; simple for people who aren't technical.
- **We decided for:**
  - **One event per target** (`webhook_target.event`, migration 137), `goal.done` or `run.finished`; a second event needs a second target. `briefing.sent` is no longer written (`briefing.send` records nothing).
  - **Filters** (`filters_json`, `targets.FILTERS`): `goal.done` by `tags` (keys) and `assignees` (agent ids), `run.finished` by `agents` (ids) and `outcomes`. Any one value of a filter matches; every filter set must; an empty one matches all. Stored canonical (the event's own keys, each sorted and unique, the empty left out), so the same filters in another order aren't a change.
  - **Checked in `targets.record`, in the caller's write:** each caller passes the facts its event's filters look at (`goals._done`: the tags of the goal or, for an occurrence, its series, and its assignee; `targets.run_finished`: the agent and outcome); a target whose filters don't match gets no row. So a non-match, like a match, commits or rolls back with the change.
  - **A `#private` goal's tags match no tag filter:** loam sends its tags empty, so a tag-filtered target that heard of it would learn the tag. An unfiltered target hears of it as before (no title).
  - **The code:** a change of event or filters needs a fresh one, as an address or the switch do: worked out again in the write from the row as it is then, audited as `targets.<id>.event` / `.filters`. Another event without filters has none: one event's filters never carry over.
  - **Targets made before:** `goal.done` if they took it, else `run.finished`, with no filters. One that took only `briefing.sent` has no event (`NULL`, which nothing matches), is paused and needs attention, saying "briefing.sent is gone: choose an event"; choosing one (with the code) clears that, and you resume it yourself. Deliveries already written stay.
  - **Settings:** the event is a radio choice; its filters are tick boxes (your tags, your agents, three outcomes), "None ticked" saying all go. An agent's id that's gone stays ticked by name ("Agent 9 (gone)") until unticked, as ids are never reused.
- **And neglected:**
  - **Filtering in the scheduler, at send time:** a filter changed after the event would decide it, and the row would be written only to be dropped.
  - **Tag ids in filters:** an unused tag is deleted and comes back with a new id; keys are what the API's own `tag=` filter matches.
  - **A filter that also matches a `#private` goal's tags:** it would tell the receiver which tags a private goal has.
  - **Checking that a filter's agents exist:** a stale id matches nothing, and a check would refuse a rename of a target whose agent was deleted.
  - **Keeping `briefing.sent` alongside, or a multi-select of events:** the owner's decision.
- **To achieve:** a target receives exactly one event, and of it only what its filters match, decided in the change's own transaction; none of that changes without a fresh code.
- **Accepting that:**
  - **A tag renamed in the planner** (another key) no longer matches a filter naming the old one: the filter shows it as a tag to untick.
  - **Changing the event clears its filters,** and both are audited.
  - **A target that took two events** keeps one (`goal.done`); the owner adds a second target for `run.finished`, with the code.
  - **Chosen fields, notes and summaries, and the shaped Send a test** are the second pull request.

**Amendment (PR 2 of 2, 2026-12-05): the fields you tick, notes and summaries on terms, and a shaped Send a test.**

- **Context:** each event sent a fixed set of fields, and the data rule was "never notes, comments or output". The owner decided that a target sends exactly the fields you tick on a sample body (today's four start ticked, the rest unticked), that a goal's notes and a run's summary may be among them on stated terms, and that a `#private` goal and a `private` run say so in place of what they hold.
- **Facing:** you see what leaves loam before it leaves, and nothing outside it ever does; a delivery and its retries are the same signed bytes; a field loam adds later leaks nowhere by default; simple for people who aren't technical.
- **We decided for:**
  - **The offer is code** (`targets.SAMPLES`): each event's fields in a delivery's order with a sample value, the issue's two bodies, served by `GET /targets` as `events` so Settings shows exactly the server's. `FIELDS` is its names but `*_truncated`, which goes with its own field; `TICKED` is the four each event sent before.
  - **The target stores names** (`fields_json`, migration 139), a nested field (`parent`, `progress`) as one, never your JSON text. Stored in the offer's order, so the same fields in another order are no change. A target made before keeps `TICKED`; one with no event yet has none, and gets its event's `TICKED` when you choose one, as a new target and a change of event without `fields` do.
  - **Built whole, trimmed when recorded:** `goal_done` and `run_finished` build every field on offer from loam's own data (a goal as `goals.to_json` reads it), and `record` writes each taker its own body, trimmed to the names it keeps that the event still offers (`trim`). The stored body is what every try sends. A field added to `SAMPLES` later is in no stored list, so no target sends it until it's ticked.
  - **Notes and a summary:** sent only when ticked, the first `CAP` (4,000) characters, `notes_truncated` / `summary_truncated` `true` when cut; labelled in Settings with the issue's words. A chat run's summary is its reply (`runs.end`), a chat message, which is never sent: it's `null`.
  - **`#private`:** a `#private` goal's `title` is `"private"` (it was `null`), `notes` `null`, `tags` `[]`, `parent.title` `null`; a `private` run's `summary` `"private"`. A `#private` goal's subgoals are all `#private` (goals.mark), so a parent's title is withheld exactly where it is.
  - **Never offered:** comments, files, a goal's colour, ceiling and copy, `done_auto` and `series_id`; a run's transcript, what tools sent or got (`tools` and `skills` are names), the notes and goals it changed, chat messages and `level_why`. The canary test ticks everything and finds none of them.
  - **The code:** a change of fields needs a fresh one, as event and filters do, audited as `targets.<id>.fields`.
  - **Send a test** posts the event as the form shapes it, unsaved (`event`, `fields`), with the sample's values, the real time and `"test": true` after `type`; no `ping` any more. It carries none of your data, so it still takes no code.
  - **Settings:** the sample as JSON, one tick box a field line in the margin (a `*_truncated` on its field's line), long values wrapping so 360px never scrolls sideways; below it, **As it will be sent**, the trimmed body as you tick. Each target's row lists what it sends.
  - **`matches` hardened:** a stored filter the event has no facts for matches nothing, rather than raising.
- **And neglected:**
  - **Paths into nested fields** (`parent.title`): the owner's decision ticks nested fields whole.
  - **`*_truncated` as a field of its own:** a cut text without it can't be told from a whole one, and it alone says nothing worth a box.
  - **Trimming at send time:** a change of fields after the event would reshape what was recorded, and a retry could differ from the first try.
  - **A preview from the server on each tick:** the trim is one line of JavaScript over the server's own sample; a round trip per tick buys nothing.
  - **Sending a chat run's summary:** it's the reply, a chat message, which never leaves.
- **To achieve:** what leaves loam is exactly the ticked fields of loam's own data for the target's one event, decided when it's recorded and the same on every try; notes and summaries only on their terms; none of it changes without a fresh code.
- **Accepting that:**
  - **An unfiltered target's `#private` goal now says `"private"`** where it said `null`: a receiver that tested for `null` tests for `"private"`.
  - **The sample's values are fixed** and Send a test's timestamp is the real one; the preview shows the sample's.
  - **`summary_truncated` is `false` today** for every run: a runner's summary is 2,000 characters at most (`runs.SUMMARY_MAX`). The cap holds if that grows.
