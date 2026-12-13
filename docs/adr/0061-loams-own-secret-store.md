# 0061 — loam's own secret store: AES-GCM in the database, under a key derived from LOAM_TOTP_KEY, after Infisical and the environment

- **Context:** loam's first run (section 5, the owner's decision 2: A; slice 4 of the plan). Someone who isn't technical must be able to give loam an integration's secret (a calendar link, a mailbox password) in the browser. Today a secret's value lives only in Infisical's `/Titan/integrations` or in `.env`, written by scripts. An integration stores a reference, a name like `OUTLOOK_ICS_URL`, and `SecretStore.resolve` (`loam/secrets.py`) looks it up when a sync runs: Infisical when configured, then the process environment. A name that starts with `LOAM_` or `INFISICAL_` (compared in upper case) is refused there and in `integrations.store._check_refs`, so loam's own settings can't be read through an integration. Every value `resolve` hands out is remembered, and `scrub` takes it out of logs, errors and agents' streamed replies (`scrub_partial`). loam already keeps some secrets in its own database: the TOTP secret (`owner.totp_secret_enc`), shared calendars' links (`feeds`), and the logins it holds and refreshes (`held_secret`, migration 21: ChatGPT, Granola, Outlook.com, Snipd). All of them are Fernet tokens under `LOAM_TOTP_KEY` itself, which `scripts/first-start.sh` creates in `.env` or Infisical's `/Titan`, which never enters the database or a backup, and without which loam won't start (`loam.auth.init`). A fresh 6-digit code is already required for a new set of recovery codes (ADR 0052): the 6-digit code is matched within one step either side, its step is claimed so it can't be used twice, and wrong codes count against the login's lockouts. Slice 5 adds the integration screens; this slice adds none.
- **Facing:**
  - **Write-only:** no value is ever shown back, logged, put in a URL or sent to an agent. Tests assert it.
  - **Nothing usable in the database:** a database file or a backup alone gives no secret.
  - **A phone for every change:** a session alone (a browser left open, a stolen cookie) can't save, replace or remove a secret, nor send one anywhere new: changing where an integration sends its secrets needs the phone too (the gate below, shipped right after this slice).
  - **Every change audited, by name, never by value.**
  - **The owner's instance unchanged:** its secrets in Infisical resolve exactly as before, outages included.
  - **No new manual step** for an existing instance, and no new key to back up.
  - **Agents unchanged:** a run gets a secret only as its runtime's subscription, as today.
- **We decided for:**
  - **The key: `LOAM_TOTP_KEY`, through HKDF.** The store's key is `HKDF-SHA256(ikm = the 32 bytes of LOAM_TOTP_KEY, salt = none, info = "loam stored_secret v1", length = 32)`, derived once when the store is built and held only in memory. Every instance already has the key, so there's nothing to create or back up. The derived key is independent of the two halves Fernet uses, so a ciphertext of this store can't be opened as a Fernet token and the other way round. The TOTP secret, the feeds and `held_secret` stay as they are.
    - **Lost or replaced key:** each stored secret becomes unreadable, as the TOTP secret and the held logins already do. Settings lists it as "Can't be read: save it again". `resolve` raises `SecretError("NAME is saved in loam but can't be read with this key: save it again")`, so the integration says so (needs attention) and doesn't silently use nothing. There's no rotation command (none exists for the TOTP key either). The ceiling, and the way up, is a `v2` prefix with a key id, which a future `titan rekey` would write.
  - **The cipher: AES-256-GCM** (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`; `cryptography` 50 is already a dependency, and Fernet comes from it too). The nonce is 12 random bytes from `os.urandom` per encryption, and every save encrypts anew. Secrets are typed by hand, so the store will see thousands of encryptions at most, far below the 2³² that random nonces allow under one key. The associated data is `b"loam stored_secret v1\0" + name`, which binds a ciphertext to its secret's name: a value moved to another row fails to decrypt. The stored form is the text `v1.` + base64url(nonce ‖ ciphertext and tag). The version is in the prefix, the HKDF label and the associated data alike, so a later format can't mistake an older one for itself.
  - **The storage: two tables in migration 0109.**
    - **`stored_secret`:** `id INTEGER PRIMARY KEY AUTOINCREMENT` (never reused), `name TEXT NOT NULL UNIQUE`, `value_enc TEXT NOT NULL`, `saved_at TEXT NOT NULL`. Replacing a value updates its row, so the id stays. Removing a value deletes its row, and saving that name again later makes a new id. The name is the reference on purpose, as it is in Infisical and `.env`: an integration that names `CALDAV_PASSWORD` resolves whatever is saved under it now.
    - **`secret_log`, the audit:** `id INTEGER PRIMARY KEY AUTOINCREMENT`, `at`, `secret_id`, `name`, `action` (`saved`, `replaced`, `removed`), `ip` and `session` (the 16-character id Settings → Sessions shows). There's no value, length or hash. It's written in the transaction that makes the change.
      - **Kept for one year,** like `gateway_log`. `secrets.purge(conn)` runs at the start (`start_database`) and in the scheduler's daily purge. It takes no `now`, and its SQL is the trigger's own expression: `DELETE FROM secret_log WHERE at < strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-365 days')`. `at` (and `stored_secret.saved_at`) is written by SQLite's own clock, in that same format (`secrets._NOW`, `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')`). If it used Python's clock, as the gateway's purge does, the two clocks could disagree. The trigger's `RAISE(ABORT)` would then roll back the whole `db.write`, the other purges with it, and at the start, loam wouldn't start.
      - **Nothing else can change it:** a `BEFORE UPDATE` trigger always raises `ABORT`. A `BEFORE DELETE` trigger raises `ABORT` for a row less than 365 days old, measured against SQLite's own clock. So the purge is the one delete that can happen, and the database holds code to that, not just review. A writer of the database file can drop the triggers; they guard against loam's own bugs, not against such a writer.
      - Each change also logs a WARNING by name with the ip.
  - **The lookup order: Infisical, then the environment, then loam's store.** The environment wins over the setting, as `LOAM_TIMEZONE` does over Settings' zone (ADR 0059). The owner decided this on 2026-11-26.
    - **The store answers only after Infisical answered that the name doesn't exist (404), or when Infisical isn't configured, and the environment doesn't have the name.** If Infisical can't be reached, `resolve` behaves as it does today: it uses the environment's value with a warning, and otherwise raises `Unavailable`. It never falls back to the store, because a value saved in loam might be one that Infisical has since replaced. The owner decided this on 2026-11-26.
    - **Saving a name that resolves elsewhere is refused.** The check is its own lookup, `SecretStore.elsewhere(name)`, over Infisical and the environment only. It never uses `resolve`, which now reaches the store: replacing a stored name would then refuse itself, and every value it checked would join the scrub set. The answer is `409 secret_elsewhere`, "NAME is set on the computer loam runs on (in Infisical or .env), and loam uses that one. Remove it there first." So the browser never makes a second copy with a different value. When Infisical can't be reached, saving is `503`, since loam can't tell.
    - **A name added to `.env` or Infisical after it was saved in loam** wins from then on. Settings marks it "Overridden: set on the computer loam runs on". The list checks the environment only, not Infisical: it makes no network call.
    - **The owner's instance is unchanged:** it has no rows. A name Infisical or the environment has never reaches the database. A name found nowhere costs one indexed `SELECT` before the `None` it got before, and an outage raises `Unavailable` as before. The messages that list where loam looked (`SecretAccessor.get`, `bundle._claude_token`) name loam's store too.
  - **The seam: `SecretStore(settings, transport=None, stored=None)`.**
    - `stored` is a callable `name → str | None` that raises `SecretError` for a row it can't read. By default it's `secrets.Stored.of(settings)`, which derives the key once and opens a short-lived connection from `settings.db_path` (`db.connect`) for each lookup. Without `LOAM_TOTP_KEY` (the orchestrator) it's `None`, and the store is skipped.
    - Because each lookup opens its own connection, it's safe from the scheduler's threads, the CLI and the bundle alike, and it shares no connection with a caller's transaction.
    - Existing callers, `SecretStore(settings)` and `SecretStore(settings, transport)`, are unchanged, and so are the tests' fake Infisical transports. A test can pass its own `stored`.
    - `loam.secrets` gains `Stored` with its seal, open, list, save and remove functions, and stays free of FastAPI and `loam.auth`, since the orchestrator imports it. The routes live in a new `loam/secrets_api.py`, as `loam.integrations` splits `store.py` from `api.py`.
  - **The names this store takes: `^[A-Z][A-Z0-9_]{0,63}$`, without the reserved prefixes.** That's stricter than a reference's `secrets.NAME`, and it catches a value pasted into the name field. A reference in lower case still resolves from Infisical or `.env`; it just can't be saved here.
  - **The fresh code gates where an integration sends its secrets** (owner, 2026-11-26: a requirement, shipped right after this slice, before any release). Otherwise a session alone points an integration at a host of its own (its server, or another reference) and triggers Test, Discover or a sync, and loam sends the secret there, wherever it's kept (loam, Infisical or `.env`).
    - **What needs a code:** making an integration, an account or the Reader's inbox that names a secret; changing one's `secret_refs`; changing its `config`, but the fields its kind declares `everyday_config`. All of `config` by default, so a field a kind adds later is gated until someone says otherwise. The everyday fields change what loam does with a destination already chosen, never which destination, which login, or what memory extracts: Honcho's `dream_at` and `send_words`; Granola's `sync_at`, `vault_id`, `folder` and `tag_rules` and Snipd's `passage` (their hosts are fixed in code, their logins held by loam); an email account's `sync_days`; a vault's paths, index settings, `sensitivity`, `owner_emails` and `obsidian_vault` (the owner, 2026-11-26). Gated after the security review (the owner, 2026-11-26): a vault's `url` and `branch`, where loam pushes the notes with the token (a push to `gh-pages` could publish the vault), and Honcho's `guidance`, which decides what memory extracts from your words, so it could be told to keep keys and passwords. A test pins each kind's everyday fields as an exact set, so adding one is a test change a review sees, and checks none names where a kind connects or pushes, who it signs in or sends as, or Honcho's guidance.
    - **Only what changes counts** (`store.destination_changes`): the checked config and references, before and after, compared field by field. Settings sends the whole config and references on every Save, so a rename asks for nothing. A stored config the kind no longer takes counts as all changed.
    - **Not gated:** a name, `enabled`, `permission`, `default_tags`, `interval_s`, an account's type, sensitivity and ceiling, a new one that names no secret (a login loam holds goes with its integration, and ids are never reused, so a new one has none), delete, and Test, Discover and Sync now themselves: what they reach can only change with a code.
    - **The routes:** `POST`/`PATCH /ui/api/integrations[/{id}]`, `POST`/`PATCH /ui/api/accounts[/{id}]` and `PUT /ui/api/reading/inbox`, the only routes that write an integration's `config` or `secret_refs`, and since the fifth slice `POST /ui/api/integrations/connect`, which makes one with its secrets for one code (ADR 0062, `gated_connect`). Each takes an optional `code`. The others that make one (the library, the Reader's feeds, Snipd's and Granola's sign-ins) make it without a secret or from the CLI. The CLI (`titan vault add`, `add-granola`, the sign-in scripts) runs on the host, where `.env` already is: out of scope.
    - **The order, as `POST /secrets`'s:** the body (422, the config and references checked as the write would), the lockout (429), the code: `400 code_required` when none came, which doesn't count against the lockouts (nothing was guessed, and the page sends the change without one first), `400 invalid_code` for a wrong one, which does. Then one write claims the code's step (`auth.claim_if_needed`), makes the change and audits it; any refusal in it rolls the claim back. `secrets_api.gated_create` and `gated_update` do this once for the three route modules.
    - **The race:** the write works out again whether the change needs a code, from the row as it is then. A request sent without one (its config as it was) that another request's change has since made a change is refused, `400 code_required`, and writes nothing. Another request claiming the same code meanwhile is `400 invalid_code`, as for `POST /secrets`.
    - **The audit: `destination_log`, the secret_log pattern** (migration 110): `integration_id` (no foreign key), its `name` then, `action` (`created`, `changed`), `fields` (`config.url, secret_refs.password`: names, never a value), `ip` and `session`, written in the change's transaction, with the same append-only and kept-a-year triggers and the same purge (`secrets.purge`). Not the sync log (`integration_log`): it keeps 200 rows an integration, a few days of syncs, and goes with the integration. Each change also logs a WARNING with the id, name, fields and ip.
    - **The web:** Settings → Sources (an integration), Settings → Channels (an account) and Settings → Reader (the inbox) send a change without a code. Answered `code_required` or `invalid_code`, the form shows the server's words and the code's field (`CodeField.svelte`, Secrets' field, now shared), focused, and Enter sends the change again with it (`lib/freshcode.svelte.ts`). Only the server decides which changes need a code, so the rule lives once.
  - **The API:** two routes on `/ui/api` only, owner-only like `instance.owner_router`, so the gate's session, Origin and CSRF checks apply. `/api/v1` answers 404, and no MCP tool exists.
    - **`GET /ui/api/secrets`** answers `{"secrets": [{"name", "saved_at", "readable", "overridden", "used_by": [{"id", "name"}]}]}`, sorted by name.
      - There's no value, length, prefix or hash.
      - `readable` comes from a trial decryption whose result is thrown away.
      - `overridden` is true when the environment has the name.
      - `used_by` lists the integrations whose `secret_refs_json` names it (accounts are integrations), so Remove can warn: "Your calendar uses it".
    - **`POST /ui/api/secrets`** with `{"code": "123456", "save": {"NAME": "value", …}, "remove": ["NAME", …]}` makes one change: every name in it, with one code, in one transaction. A screen with a username and a password (slice 5) asks for one code, not one for each field 30 s apart. It answers 200 with the list.
    - **The order of checks**, cheapest first, so a mistake in the request doesn't use up the owner's code:
      1. The body (422): names as above, at most 20, none in both lists. Values are a pydantic `SecretStr`, kept exactly as typed. A value shorter than `secrets.MIN_SCRUB_LEN` (6) is refused: "That's too short to be a secret. loam takes 6 characters or more." `scrub` would never redact a value that short. The longest is 8,192 characters.
      2. The lockout (429), one query, so a locked-out caller makes loam do no Infisical lookups.
      3. Each name: a removed one must be stored (404), and a saved one must not resolve elsewhere (409, or 503). This may call Infisical.
      4. The code (400), then the write. No network call happens inside the write transaction: every Infisical lookup is done in step 3. Otherwise the write lock would be held for up to 10 s per name, and concurrent requests would hit `busy_timeout`.
    - **The fresh code: ADR 0052's, shared, in the write's transaction.** `new_recovery_codes`' check becomes three functions in `loam.auth`, used by both routes and by the gate PR: `refuse_if_locked(conn, request)`, the lockout alone (step 2); `fresh_code(conn, request, code, what)`, the lockout again and the code, answering its step; and `claim_step(conn, step)`, inside the write.
      - `fresh_code` reads the code outside any transaction: `match_totp` (one 30 s step either side, so a code still works up to 30 s after the app stops showing it). A wrong code is recorded as a failed login attempt in its own commit (400 `invalid_code`), as today.
      - **Claiming the step happens inside the caller's `db.write`,** alongside the rows and the audit: the `UPDATE owner SET totp_last_counter …` runs without a commit of its own. `_claim_totp_step`, which commits in its own `with conn`, stays the login's. If the write fails, the claim rolls back with it, and the owner's code still works.
      - A claim that finds the step taken (a concurrent request) raises 400, and the transaction rolls back. No failed attempt is recorded for it: the code was right, and a request that lost a race isn't a guess. The same holds for a new set of recovery codes, which until now recorded one.
    - **Replace is a save over an existing name** (audited `replaced`). Inside the write, the upsert itself decides `saved` or `replaced`. A remove whose `DELETE` matches no row (one removed since step 3) answers 404, and the transaction rolls back, which gives the code back. **Remove needs a code too** (owner, 2026-11-26). Removing a name an integration still uses is allowed, after `used_by`'s warning: the integration then says the name isn't found.
    - **Never an echo:** error messages name names, never values. The 422 handler (`loam.http`) already answers only `loc` and `msg`, and pydantic's `msg` holds no input; a test pins it. `SecretStr` keeps the value out of any repr.
    - **`remember` only for an accepted change:** each saved value is added to the scrub set inside the transaction, after the step is claimed and before the rows are written. Never before: a refused request must not grow the set. Otherwise a session alone could flood the redaction that every log line and every agent's streamed reply goes through (`scrub_partial`).
  - **Leaks, place by place:**
    - **Logs:** the routes log names and ips only.
      - **Tracebacks are scrubbed too.** Today `RedactingFilter` scrubs the message only, and only on the `titan`, `httpx` and `httpcore` loggers. A logger's filter doesn't see records from its child loggers, nor uvicorn's.
      - Now the filter also sets `record.exc_text = scrub(logging.Formatter().formatException(record.exc_info))` when there's `exc_info`, and scrubs `record.stack_info`. A handler that finds `exc_text` set uses it as it is.
      - `install_redaction` also attaches the filter to every handler of the root, `uvicorn` and `uvicorn.access` loggers. The root's handler comes from `basicConfig` in `create_app`. uvicorn's `default` handler is where `uvicorn.error` writes tracebacks, and uvicorn configures it before it calls the app factory. Every record that's written out passes through one of these. The filters on the `titan`, `httpx` and `httpcore` loggers stay as they are, so a handler a test or a library adds there still gets scrubbed records.
      - A value is decrypted only by `resolve`, which remembers it, and by the list's trial decryption, which keeps nothing. So no stored value reaches a log before `scrub` knows it.
    - **HTTP:** `/ui/api` is already `no-store`, and the value only ever travels in a POST body, never a URL. The answer is the list.
    - **The runner and agents:** nothing changes. A bundle carries its runtime's subscription only (`bundle.SUBSCRIPTIONS`), through `resolve`. If slice 6 stores `CLAUDE_CODE_OAUTH_TOKEN` here, it reaches a Claude Code run exactly as the Infisical copy does today. Agent tokens can't reach `/ui/api`, and can't change an integration.
    - **Backups:** `titan backup` copies the database, so it holds the names, the audit and the ciphertexts, never the key. `titan export` lists its tables explicitly, and neither of these tables is in it.
    - **The `titan` CLI:** no command is added, and none prints a value.
    - **The browser:**
      - The field is `type="password"` with `autocomplete="new-password"`, `spellcheck="false"` and `autocapitalize="off"`. A password manager then won't fill in loam's own password, which would otherwise be sent to a third party as the integration's password. Chrome and Safari may still offer to save the typed value as a password after the form is sent; it is saved only if the owner accepts.
      - The field's state is cleared after a save, and the server never sends a value to fill it with.
      - A save is a plain `fetch`, never the outbox (ADR 0057, which takes only ticks and captures), and the offline view (ADR 0055) doesn't keep the list.
  - **The UI in this slice: one small page, Settings → General → Secrets** (owner, 2026-11-26).
    - One sentence says what it is.
    - The list shows each name, when it was saved, "Can't be read" or "Overridden" where they apply, and what uses it, with **Remove**. Remove warns when something uses the secret, and asks for the code.
    - **Save a secret** takes a name, a value and the 6-digit code; an existing name replaces its value. After a save, the value field is empty and the row says "Saved".
    - It is how the owner checks this slice by hand, the real field the e2e needs, and the one place to remove a secret whose integration is gone. Slice 5's screens reuse its field, and hide names behind plain words.
- **And neglected:**
  - **A new key (`LOAM_SECRETS_KEY`):** it would be a new manual step for every instance and a second thing to back up. Whoever holds `.env` holds both anyway.
  - **`LOAM_TOTP_KEY` as the AES key itself:** one purpose's ciphertext could then be tried as another's.
  - **Fernet, as `held_secret` uses it:** it takes no associated data, so the name binding would be a check on a field inside the plaintext, done by hand.
  - **Rows in `held_secret`:** it would mix two formats and purposes in one table, and its internal names (`chatgpt_login`, `login:3`) would share the namespace that references use.
  - **loam's store first:** a value saved in the browser would silently beat the host's own configuration. That's the opposite of ADR 0059.
  - **The store as a fallback when Infisical is down:** it might hand out a value Infisical has since replaced (owner, 2026-11-26).
  - **A 'sudo' window after one code:** a session would hold a state that the 'fresh' rule exists to rule out. One request for many names does the same job.
  - **Showing the last 4 characters or the length:** that tells an attacker something and the owner nothing they need.
  - **The redaction filter on a longer list of loggers, instead of on the handlers:** a logger's filter misses its children's records. Handlers see every record that's written out.
  - **An audit kept for good, with no delete trigger:** the owner chose a year, like the gateway's log.
  - **Writing `.env` from the browser (option B):** rejected by the owner on 2026-11-14.
  - **API only, with no page:** the slice couldn't be checked by hand, and there'd be no real field for the browser tests.
- **To achieve:**
  - A secret typed once in the browser, used by integrations through the same `resolve` as before, and never shown, logged or put in a URL again.
  - A database or backup that leaks alone gives nothing.
  - A browser left logged in can't change a secret, nor send one anywhere new.
  - The owner's Infisical instance runs as before, outages included.
- **Accepting that:**
  - **`.env` together with a backup gives every stored secret,** as it already gives the TOTP secret and the held logins. On an install without Infisical, both often sit on one disk. The store protects copies that leave the machine, not the machine.
  - **A session without the phone can still use what the owner set up:** Test, Discover and sync an integration against the destination the owner chose, switch one off, delete it, rename it, change an everyday field, and grant agents what it may. An account's ceiling and agents' Send grants stay session-only (the owner, 2026-11-26): an agent granted Send sends through an account the owner made, never with a secret to a new host. None of that sends a secret anywhere new.
  - **An agent run the session starts carries the runtime's subscription token** (Claude Code's or ChatGPT's) in its bundle, as every run does, and could hand it back, into a note or a comment. The owner decided on 2026-11-26 not to gate agent runs for this: the threat model's row for a logged-in browser says so.
  - **Making or changing an integration with a secret asks for the phone** every time, a code each: a second such change within 30 s waits for the authenticator's next code. The browser tests wait for it too, so the e2e suite takes longer.
  - **Someone who can write the database can delete a row or put back an older ciphertext of the same name:** the AEAD stops a value moving between names, not a rollback. A writer of the database already has worse options.
  - **The list doesn't notice a name added to Infisical later;** saving checks Infisical, listing doesn't.
  - **A value kept exactly as typed** can include a stray space at the end. Slice 5's connection check is what catches it.
  - **A value saved by a request whose write then failed stays in the scrub set** until the process restarts. That's harmless: only an accepted code gets that far.
  - **The delete trigger uses SQLite's clock,** not the scheduler's: a purge test inserts rows dated more than a year back, rather than moving a fake clock forward.
  - **The name `LOAM_TOTP_KEY` now undersells the key.** It isn't renamed: every install's `.env` and Infisical have it under that name. The docs call it "loam's key" and say it protects saved secrets too (INSTALL.md, OPERATIONS.md §F).

## Threat model

| Who has | Gets | Doesn't get |
| --- | --- | --- |
| The database file, or a backup | Names, saved times, the audit with ips, ciphertexts | Any value: the key isn't there |
| `.env` alone (or Infisical's `/Titan`) | The key, and whatever `.env` holds in plain text already | Anything in loam's store: the ciphertexts aren't there |
| `.env` and a backup | Every stored secret, the TOTP secret and the held logins, as today | — |
| A logged-in browser, without the phone | The names, when they were saved, and what uses them. Through a save's 409 or 503, whether a name is set in Infisical or the environment, with up to 20 Infisical lookups per request that no lockout counts. Test, Discover and sync against the destinations the owner chose. **One value, indirectly:** the runtime's subscription token (Claude Code's or ChatGPT's) travels in an agent run's bundle, and a run the session starts could hand it back, into a note or a comment. The owner decided on 2026-11-26 not to gate agent runs for this. | Any other value: through the secrets API, or by pointing an integration, an account or the Reader's inbox at a host of its own (making one with a secret, or changing its references or where it connects, needs a fresh code); any save, replace or removal (each needs a fresh code); loam's own settings (`LOAM_*`, `INFISICAL_*`). |
| The phone's code, without a session | Nothing: the routes need a session first | — |
| An agent (run token, MCP, a run with Bash) | Its runtime's subscription during the run, as today | `/ui/api` (no session), any route or tool that lists or reads secrets, or an integration's references or config (owner-only) |
| A shell in loam's container, or root on the host | Everything: the key is in the process environment | — (out of scope, as today) |

## Test plan

- **`tests/test_secrets.py` (the store):**
  - **Round trip:** two saves of one value give two different ciphertexts.
  - **The name binding:** a ciphertext moved to another name's row doesn't decrypt. `resolve` raises a `SecretError` that names the name and holds no value.
  - **Purpose separation:** one assertion, that a stored ciphertext isn't a Fernet token under `LOAM_TOTP_KEY`.
  - **Another key:** the list says `readable: false`, and `resolve` asks for the secret to be saved again.
  - **The lookup order,** with Infisical's fake transport:
    - Infisical beats the environment, which beats the store.
    - When Infisical is unreachable, a name only the store has raises `Unavailable`, and the store isn't asked.
    - When Infisical answers 404, the store answers.
    - With no rows, the owner's case, every result and error is as before.
  - **The seam:** `SecretStore(settings)` without `LOAM_TOTP_KEY` skips the store. A lookup from another thread works.
- **`tests/test_secrets_api.py` (the routes):**
  - **The gate:** no session gives 401. A missing CSRF token or a foreign Origin gives 403. An agent token under `/api/v1` gets 404.
  - **The body:** a lower-case name, a name with a reserved prefix, and a value of 5 characters are each a 422 in plain words.
  - **The code:**
    - A wrong code gives 400 and counts toward the lockout. The same code again, in the same step, gives 400. At the lockout the answer is 429, and Infisical isn't called.
    - A 422, 404 or 409 leaves the code usable.
    - **A write that fails after the code was accepted** (a forced error inside the transaction) leaves the code usable, and writes no rows and no audit.
  - **Elsewhere:** a name set in the environment gives 409, and so does one set in fake Infisical. With Infisical down, the answer is 503. No refusal writes anything.
  - **Changes:** saving many names with one code works, and the batch is atomic. Replacing keeps the id. Removing, then saving the name again, gives a new id. `used_by` names the integration that references a name.
  - **The audit:**
    - One `secret_log` row per change, with name, action, ip and session, and a WARNING line per change.
    - An `UPDATE` of a row aborts, and so does a `DELETE` of a recent one. The purge deletes a row dated more than a year back, and keeps a recent one.
  - **The scrub set:** a refused request (422, 429, 404, 409, 400) leaves it unchanged. An accepted save adds the value.
- **The no-leak sweep:** one test, with a canary value of 40 random characters. The sweep:
  1. Saves it, replaces it, and lists.
  2. Fails each refusal: 422 with an over-long value, 400, 404, 409.
  3. Tests, discovers and syncs a CalDAV integration that uses it as its password, against a fake server.
  4. Forces an unhandled exception that carries the canary, through a child logger (`loam.x`) and through `uvicorn.error`.

  Then it asserts that the canary, its URL-quoted form, and the base64 of `user:canary` (Basic auth) appear in none of:
  - any response's body or headers,
  - any line the handlers wrote, tracebacks included,
  - `integration_log` (the sync log),
  - the bytes of `loam.db`, its `-wal`, or a `titan backup` copy,
  - `titan export`,
  - a bundle for an agent.
- **`tests/test_destination_gate.py` (the gate):** each route (a new integration, its server, its references, a new account, its server, a new Reader inbox, its host) refuses without a code (`code_required`, not counted) and with a wrong one (`invalid_code`, counted), writes nothing and starts no sync, refuses a code another change used, and takes a fresh one, audited by id, name and field names. A rename, a switch, the interval and tags, and config and references sent again unchanged need no code; Honcho's `dream_at` and `send_words` don't, its server and guidance do; a vault's paths don't, its `url`, `branch` and token do; the lockout answers 429 to a change sent without a code too; a new one without a secret doesn't. A bad body is 422 before any code, and the lockout 429 before the code, while a rename still works. The race: a code claimed meanwhile is 400 and writes nothing; a row changed meanwhile so that the change needs a code is `code_required`. A write that fails after the code leaves it usable. The audit's triggers and purge. The existing tests that make integrations and accounts through the API pass a fresh code (`owner.code()`, conftest), with no test-only way around the gate.
- **vitest:** the page's two rules worked out in `web/src/lib/secrets.ts`: a name the server would refuse, never repeated back, and what Remove warns of. The SPA has no component tests in vitest, so the field being empty after a save is the e2e's.
- **e2e, desktop with the keyboard and a phone at 360px:**
  - Save a secret with a code. The list says "Saved", the field is empty, and the page's HTML doesn't contain the value. The field is `type=password` with `autocomplete=new-password`.
  - Replace it, and remove it, each with a code. Remove warns when an integration uses the secret.
  - A wrong code says so in plain words.
  - Nothing scrolls sideways.

## Amendment (2026-12-04): your main address is a reset route, so changing your addresses is gated

- **Context:** loam mails a password reset's link to your main email address (Settings → You → Addresses). Which address is main (`PATCH /ui/api/recipients/{id}`) and removing one of yours (`DELETE /ui/api/recipients/{id}`) needed only a session, so someone with a session and a live 6-digit code could point the link at their own mailbox, remove your other addresses, and reset the password without knowing it, while changing the password itself asks for the current one.
- **Facing:** the gate's rule, a fresh code where loam sends a password or a key: a reset link is one.
- **We decided for** (the owner, 2026-12-04): a fresh code, in the gate's order (`auth.code_if_needed`, claimed in the write by `auth.claim_if_needed`, worked out again there), for
  - **a change of which of your addresses is main:** making another one main, or unmarking it (none main: the reset has nowhere to go). Saying the same again is free.
  - **removing one of your own addresses** (the mail that says the password changed goes to each of them). An agent's allowlist entry stays free to remove.
  - **a change of an address's value:** no route does it today (an address is removed and added); one that's added later takes the code.
  - Each change is audited in `destination_log` under loam's own id, as `recipients.<id>.main` or `recipients.<id>.removed`, never the address. Settings asks for the code with the page's usual field (`CodeField`, `lib/freshcode`).
- **And neglected:** a code for adding an address (it only adds where loam may reach you, and making it main is gated); the current password instead of a code (Settings' other gated changes ask for the code, and it's one prompt to learn).
- **To achieve:** a session alone can't redirect a reset.
- **Accepting that:** one more code prompt when you set up or tidy your addresses. `titan main-address`, on the computer loam runs on, needs none.

## Amendment (2026-12-13): the Claude subscription's token isn't saved here

- **Context:** #71 (ADR 0071): no field in loam takes the token `claude setup-token` prints, as Anthropic's terms don't let third-party apps collect or store Claude.ai credentials. This store took it under `CLAUDE_CODE_OAUTH_TOKEN`, and Claude Code runs read it from here (`bundle.subscription`).
- **Facing:** the rule without a side door, and no Claude Code run stopped by it.
- **We decided for** (the owner, 2026-12-13): `POST /secrets` refuses a save of `CLAUDE_CODE_OAUTH_TOKEN`, a replace too, with a 422 in words pointing to Settings → Agents → Providers → Claude and the host step (`install.sh --agents` from a release, `scripts/claude-token.sh` in a checkout). Removing it still works, and one saved before still resolves for runs. An integration's or account's `secret_refs` can't name it either (`integrations.store`, in any case), so none can send it to a host of its own; a row naming it before still resolves.
- **And neglected:** adding the name to `secrets.reserved()`: `SecretStore.resolve` asks it too, so no run could read the token from anywhere; deleting saved tokens in a migration: runs would stop until the owner did the host step.
- **To achieve:** the browser never takes the token, and nothing breaks on an update.
- **Accepting that:** a token saved here before stays until the owner removes it.

Status: accepted; implemented in the fourth slice, and the gate on where integrations send their secrets in the PR right after it. ADR 0066 puts every change of a source's level, either way, behind the same gate, the first amendment above puts changing or removing your own addresses behind it too, and the second refuses a save of the Claude subscription's token.
