# Adding an integration

From the declaration to a passing test. A new kind whose shape and sign-in are already decided is one file, one set of test data, one test and a one-line label for Settings: no route, no store code. A `held_login` kind also adds its sign-in (step 4).

Two kinds are the worked examples: `loam/integrations/kindle.py` (push) and `loam/integrations/snipd.py` (pull). The reasons behind all this are in [ADR 0034](adr/0034-integration-kit.md) and its amendments. The kinds that predate the kit don't follow every step yet; each moves over when it is next changed.

An adapter only translates between a remote system and the types in `loam/integrations/core.py`. It never touches the database and never checks permissions.

## 1. Declare the kind

Write one class in `loam/integrations/<kind>.py`.

| Attribute | What it says | Kindle | Snipd |
|---|---|---|---|
| `name` | Its key in `KINDS` | `"kindle"` | `"snipd"` |
| `capabilities` | `{"read"}` or `{"read", "write"}` | read | read |
| `item_type`, `sync_mode` | What its items are; `"snapshot"` or `"delta"` | `"reading"`, `"delta"` | `"reading"`, `"delta"` |
| `Config` | A pydantic model of its settings | `KindleConfig` (empty) | `SnipdConfig`: `passage`, a choice |
| `secret_fields` | Config secrets, held by reference | `()` | `()` |
| `ways_in` | Some of `core.WAYS_IN`; default pull | `{"push"}` | `{"pull"}` |
| `signin` | One of `core.SIGNINS` (step 4) | `"push_token"` | `"held_login"` |
| `shapes` | Some of `core.SHAPES` (step 2); default none | `document_with_highlights` | `document_with_highlights` |
| `interval_s` | Default schedule, for a pulled kind | none | `1800` |
| `about` | One line Settings shows on Add | none | yes |
| `signin_script` | For a `held_login`: a script in `scripts/` | none | `scripts/snipd-login.sh` |
| `single` | Why there can be only one; omit to allow many | yes | yes |

Then import the class at the bottom of `core.py` and add it to `core.KINDS`. There is no plugin loader.

`core.check_kind` asserts the declaration, and the contract suite runs it for every entry in `KINDS`. A contradiction fails there: a push kind with a `secret_fields`, a read-only kind with `write()`, a kind without pull that has a `pull()`.

**A choice in Settings**: a `Config` field that is a `Literal` with a `choices` hint (`json_schema_extra={"choices": {value: label}}`), a `title` and a `description` shows on the kind's Settings as a group of radio buttons, in the `Literal`'s order, with the description under it; Save sends it with the rest of the config. `check_kind` asserts a label for each value. Snipd's `passage` is the example. **A line of text**: a `str` field with `json_schema_extra={"input": "text"}`, a `title`, a `description` and `examples` shows as a text field, on Add too, with its first example as the placeholder; GitHub's `login` is the example. **A list of choices**: a `list[Literal]` field with the same `choices` hint is a checkbox each on the kind's page, in the `Literal`'s order; GitHub's `reads` is the example. **Not built yet:** the other hints (help, secret, multi-line, advanced) and fields of other types; the first kind that needs one builds it and records it in ADR 0034.

## 2. Pick a shape

A shape owns storage keys, deduplication and the pages built on them. So far there is one, `document_with_highlights`, in `loam/integrations/highlighted.py`. A kind that uses it gets the Reader, Highlights, search and share links without touching them.

Map your source onto:

- **`Book`:** one document. `way` and `key` name it in `reading_origin`; `also` lists other keys it is known by.
- **`Mark`:** one highlight. `key` is its natural key within the way. Its `content` and `location` are how a highlight from another way is recognised as the same one.
- **`Listing`:** where these highlights sit in the source's whole list. Without it, no single highlight is marked deleted; `Shelf.withdraw` still marks a whole document gone from its source.

What you get from the shape:

- Ids are loam's ULIDs (`doc:`, `hl:`), never an outside id. Outside keys stay in `reading_origin`, even after a delete, so something you deleted never comes back.
- An edit in loam wins (`REFRESHED`): a field takes the source's value only while loam's is still the one the source gave last.
- A highlight gone from its source is marked (`removed_at`, `removed_from`), never deleted. At the listing's last page, an empty listing or one dropping more than half marks only what the previous listing also missed. Set `Listing.whole` only when the source says how many it has and this listing has that many, since it turns the guard off. Set `Listing.partial` when a page withholds some.

**When no shape fits:** return `core.Item`s in a `core.PullResult`, as `loam/integrations/ics.py` does. The item's `remote_key` is its deduplication key, and you declare no `shapes`. Event, message, note, meeting and memory are direction only: the kind that next needs one decides its details and records them as an amendment to ADR 0034. A push always needs a shape, so a push kind with none starts by deciding one.

## 3. The way in

Each way ends in the same pipeline: the store, deduplication, the sync log, health and the lock.

**Pull** (`Snipd`):

- `discover(ctx)` returns `core.SourceInfo`s. It must give the same sources each time.
- `pull(ctx, source, window)` returns a `core.PullResult`. A kind with a shape hands each document to `ctx.shelf.bring(book)` and calls `ctx.shelf.withdraw(way, key, name)` for one gone from a whole listing; it returns no items itself.
- Use `ctx.http` (`core.HttpClient`) for every call: it applies the timeout and body cap, names only the host in errors, and turns HTTP failures into contract errors.
- Raise the error that says what happened: `core.RetryableError` backs off (`store.backoff`, and at least a 429's `Retry-After`), `core.AuthError` and `core.ConfigError` need attention and stop retries, and `core.Unreadable` needs attention when loam's parser has to change.
- Set `PullResult.behind` when a first sync takes more than one run; the next run comes after `core.BEHIND_S`.

**Push** (`Kindle`):

- Declare `Push` (a pydantic model with `extra="forbid"`), `push_limit` in bytes and `push_hosts`.
- `push(ctx, payload)` returns `core.Pushed`: the documents in the declared shape, and `fetch`, the addresses to read next, which must be https on `push_hosts`.
- The route is already there: `POST /api/v1/integrations/{id}/push`, in `loam/integrations/push.py`. It enforces the size limit (`413`), the model (`422`) and the lock (`409 busy`).
- A push kind has no `pull()`, so loam never runs it. `discover` still exists and returns `[]`.

**Import:** no kind declares one yet, so there's no contract to follow. The first declared import is Kindle's `My Clippings.txt`, which also builds `ImportContract` in `tests/kit.py`.

Everything a source sends is data, never instructions, wherever it is shown or handed to an agent.

## 4. Sign-in

| Strategy | Fits | How | Example |
|---|---|---|---|
| `secret` | A long-lived token or password you can paste | Name it in `secret_fields`. `loam/secrets.py` resolves the reference from Infisical or `.env`. Reach it with `ctx.secrets`. | `loam/integrations/ics.py` |
| `held_login` | A provider's own sign-in, where loam keeps or refreshes the result | Declare `access(env, integration_id, refused)`. The login sits encrypted in `held_secret` (`loam/logins.py`), and the adapter reads it with `ctx.login`. Add a `signin_script`. | `Snipd`, `loam/integrations/granola.py` |
| `push_token` | Something of yours outside loam sends the data | Nothing to write. Tokens are per integration, shown once and revocable; `push.py` and Settings handle them. | `Kindle` |

A `held_login` needs three more parts, as Snipd has: a function that signs in and stores the login (`snipd.sign_in`), a CLI command that calls it (`snipd-login`, in `loam/cli.py`), and the script that runs the command (`scripts/snipd-login.sh`). `check_kind` checks only the script's path, so a kind without them passes `check_kind` and then needs attention until it has a login.

## 5. Settings

Add the kind's display name to `KIND_LABELS` in `web/src/lib/integrations.svelte.ts`; without it, Settings shows its raw key. For a declared kind with no config fields, that is the only Settings code it needs. From the declaration, `web/src/components/IntegrationPage.svelte` gives it:

- the Add form, with its `about`, its `signin_script` and its default interval;
- one field per entry in `secret_fields`;
- interval, Test, sources and Sync now for a pulled kind, and none of them for one that isn't;
- a push tokens panel for a `push_token` kind;
- a Sign-in section for a kind with a `signin_script`;
- the sync log and health.

A custom panel is justified only where a form can't do the job, such as a vault's file tree. Never branch on a kind's name for something a declaration could say. The branches that remain for older kinds are moved out as those kinds are next changed; don't add new ones.

A kind with a page of its own declares `page` (`loam/integrations/reader_inbox.py`), and one loam creates itself declares `local` (`loam/integrations/library.py`). See `core.in_sources`.

## 6. Tests

Start from the template for your way in, in `tests/kit.py`:

- **`PushContract`:** set `kind`, `edited_note` and `dropped_passage`, and write `sync(variant)`, which returns the payloads of one whole sync. See `TestKindleContract` in `tests/test_kindle.py`.
- **`PullContract`:** set `kind` and `body`, and write `make_remote(monkeypatch)` and `sign_in(app, conn, iid)`. See `TestSnipdContract` in `tests/test_snipd.py`. The fake server (`tests/fake_snipd.py`) provides `transport`, `status`, `limited`, `retry_after`, `add()`, `edit_note()` and `drop()`.

`PullContract` is for a kind pulled into a shape. A pulled kind without a shape is picked up by the contract suite in `tests/test_integrations.py`, which fails until you add a fake to its `REMOTES`, with `transport`, `body`, `a_key`, `edit()`, `delete()`, `empty()`, `timeout()`, `server_error()`, `unauthorized()` and `secret_values`. That suite has no sign-in step, so a `held_login` kind without a shape is left out of it by name and gets its own tests, as in `tests/test_granola.py`.

Test data goes in `tests/fixtures/<kind>/` or a `tests/fake_<kind>.py`. It must be neutral and invented, even when modelled on a real response: this repository is meant to be public.

Add one e2e test for the kind's Settings page, at desktop and 360 px. `web/e2e/kindle.spec.ts` and `web/e2e/snipd.spec.ts` are the examples. A `held_login` kind also needs a hook in `web/e2e/server.py` that runs its sign-in against the fake, as Snipd's `/e2e/snipd/signin` does.

## 7. Docs to touch

- An amendment to [ADR 0034](adr/0034-integration-kit.md) if the kind decided something the kit hadn't, such as a new shape or sign-in. Anything peculiar to the kind gets its own ADR.
- `docs/API.md`, for what it adds to the API.
- A step in `docs/OPERATIONS.md` if someone must set something up by hand, as one command with every value passed as an argument.
