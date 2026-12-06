"""The `snipd` kind (ADR 0036): your Snipd snips, pulled every 30 minutes through the export API Snipd's own
Obsidian plugin uses (`https://api.snipd.com/v1/public/api/obsidian/…`), undocumented and shaped for Obsidian.

It's a declared kind (ADR 0034): pulled (`ways_in`), signed in with a login loam holds (`held_login`: the token in
`held_secret`, loam.logins), and its items are the document-with-highlights shape's (loam.integrations.highlighted):
each episode a `doc:` of the library's source, `highlights_only`, category `podcasts`, its snips `hl:` under it, all with
loam's own ULIDs and kept by `reading_origin` (way `snipd`: `episode:<id>`, `snip:<uuid>`). The integration holds the
sign-in, the sync log, health and its run lock; its one source ("Snips") holds the sync's place (its cursor). Nothing
is stored in it: each episode goes into the library through `Ctx.shelf`, under the library's run lock.

**Sign-in is a pairing** (`sign_in`, scripts/snipd-login.sh, as Outlook's device code is): loam makes a UUID with a
CSPRNG, shows the address to sign in at, and long-polls Snipd until it answers the token, within PAIRING_S. Anyone who
has the UUID can collect the token, so it is a secret until then: shown only to you, remembered for redaction, never
logged, used for one pairing. The token is opaque, with no expiry or refresh the clients know of; loam keeps it
encrypted and remembers it for redaction at every use. A 401 or 403 means it no longer works: needs attention, and the
script signs in again. Nothing redirects back to loam, so it works behind a tailnet.

**A sync** (`pull`), at most one request a second (PACE), a 429 waiting as long as it says:
- a round starts with the listing (`fetch-export-metadata`): episodes changed since the high-water mark (`updated_after`,
  the largest `latest_snip_update_ts` the listing showed), or, once a day, all of them (the reconcile);
- each changed episode is exported whole (`export-episode-snips`, without `updated_after`), at most EXPORT_MAX an
  export out of the batches Snipd made (EXPORT_TIMEOUT each), read by the template contract (loam.integrations.snipd_export), and brought into the library by the
  shelf, which updates what loam holds by "your edit in loam wins" and keeps what you deleted deleted;
- a snip gone from its episode is marked "Deleted on Snipd" only when the export has as many snips as the listing said
  (`Listing.whole`); an episode gone from the daily listing, or listed with none left, has all its snips marked, by
  the listing, guarded as store._keep_only is (an empty listing, or one dropping more than half the episodes, marks
  only what the last one missed too);
- the mark moves only when every episode of the round is stored. A round too big for one run (a first sync) goes on a
  minute later (`behind`) from where it stopped (the cursor's `todo`), and a 429 after some progress keeps it;
- a switch of what a snip's passage is (`SnipdConfig.passage`) starts a reconcile at once that exports every
  episode again: the cursor keeps the passage its episodes were stored with.

Everything Snipd answers is outside data, never instructions, wherever it's shown or handed to an agent; its links and
images are kept only as web addresses (library.web). loam sends its own User-Agent (core.HttpClient's), never the
plugin's.
"""

import io
import json
import re
import secrets
import sqlite3
import time
import uuid
import zipfile
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cmp_to_key
from typing import Literal
from urllib.parse import quote as urlquote

from pydantic import BaseModel, ConfigDict, Field

from loam.integrations import core
from loam.integrations import snipd_export as export
from loam.integrations.highlighted import Book, Listing, Mark

API = "https://api.snipd.com/v1/public/api/obsidian"
SIGN_IN = "https://app.snipd.com/obsidian/auth"
WAY, NAME = "snipd", "Snipd"  # its keys in reading_origin; and as a snip it no longer has says: "Deleted on Snipd"
SOURCE = core.SourceInfo("snips", "Snips")
PACE = 1.0  # seconds between two requests to Snipd, at least
RECONCILE = timedelta(days=1)  # the whole listing, at most this long apart
BUDGET_S = 60.0  # seconds a run starts exports for; the rest a minute later (`behind`)
EXPORT_TIMEOUT = 90.0  # seconds one export may take: Snipd renders every snip of it (the CLI waits without a limit)
EXPORT_MAX = 10  # episodes one export asks for at most: Snipd's batches are split, so one stays small and quick
PAIRING_S = 600  # seconds the sign-in waits for you
POLL_S = 120.0  # seconds one long-poll may be held
TOKEN_MAX = 4096
_clock = time.monotonic  # a run's budget's clock (the tests')
MISSING = "loam holds no Snipd sign-in: scripts/snipd-login.sh signs in"
REFUSED = "Snipd refused loam's sign-in (HTTP {status}): scripts/snipd-login.sh signs in again"


class LoginError(Exception):
    """The sign-in didn't complete; the message says why and is safe to show."""


class SnipdConfig(BaseModel):
    """What a snip's passage is: its transcript, with the snip as you made it in Snipd as its note (`transcript`,
    the default), or the snip itself, its note left for yours (`snip`). `choices` labels each in Settings (ADR 0034 §1)."""

    model_config = ConfigDict(extra="forbid")

    passage: Literal["transcript", "snip"] = Field(
        "transcript", title="A snip’s passage", json_schema_extra={"choices": {"transcript": "Transcript + snip", "snip": "Snip only"}},
        description="Transcript + snip: the passage is what was said, and the snip as you made it in Snipd (its quote, points and"
                    " takeaway) is its note, which may be Snipd’s AI’s. Snip only: the passage is the snip, its note left for yours; a snip"
                    " without one shows its transcript, and no transcript is kept. A switch exports every episode again at the next sync;"
                    " a note you wrote in loam stays.")


# --- Snipd's API ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Listed:
    """An episode as the listing shows it: its id, its snips' count, and when one of them last changed."""

    id: str
    total: int
    at: str | None


class Client:
    """The two calls a sync makes, paced (PACE) and with the token as a bearer only to api.snipd.com (no redirect)."""

    def __init__(self, http: core.HttpClient, token: str, sleep: Callable[[float], None] = time.sleep):
        self.http, self.token, self.sleep = http, token, sleep
        self._last: float | None = None

    def _call(self, method: str, url: str, body: dict | None = None, timeout: float = core.HTTP_TIMEOUT):
        if self._last is not None and (wait := PACE - (time.monotonic() - self._last)) > 0:
            self.sleep(wait)
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json, application/zip"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            res = self.http.request(method, url, headers=headers, content=json.dumps(body) if body is not None else None, redirects=False,
                                    own=(401, 403), timeout=timeout)
        except core.TooLarge:  # retrying can't make it smaller: loam's caps have to change
            raise core.Unreadable(f"Snipd's answer to {url.rsplit('/', 1)[1]} is larger than loam reads ({core.MAX_BODY // (1024 * 1024)} MB)",
                                  code="too_large") from None
        finally:
            self._last = time.monotonic()
        if res.status_code in (401, 403):
            raise core.AuthError(REFUSED.format(status=res.status_code))
        if res.status_code != 200:  # the API moved, or no longer takes what loam asks: loam has to change
            raise core.Unreadable(f"Snipd's export API answered HTTP {res.status_code} to {url.rsplit('/', 1)[1]}; it may have changed",
                                  code="changed")
        return res

    def listing(self, after: str | None) -> list[list[Listed]]:
        """`fetch-export-metadata`: the episodes in Snipd's batches; with `after`, those changed since."""
        res = self._call("GET", f"{API}/fetch-export-metadata" + (f"?updated_after={urlquote(after, safe='')}" if after else ""))
        try:
            body = res.json()
            batches = [[Listed(e["episode_id"], int(e["total_snip_count"]), e.get("latest_snip_update_ts") or None) for e in b["episodes"]]
                       for b in body["episode_batches"]]
            indexes = [b.get("index", i) for i, b in enumerate(body["episode_batches"])]
            whole = body["episode_batch_count"] == len(batches) and indexes == list(range(len(batches)))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise core.Unreadable(f"{export.CHANGED} (its listing)", code="changed") from None
        if not whole:  # a listing short of a batch would read as episodes gone: never taken
            raise core.Unreadable(f"{export.CHANGED} (its listing says {body['episode_batch_count']} batches and has"
                                  f" {len(batches)}, or skips one)", code="changed")
        if not all(isinstance(e.id, str) and e.total >= 0 and (e.at is None or isinstance(e.at, str)) for b in batches for e in b):
            raise core.Unreadable(f"{export.CHANGED} (its listing)", code="changed")
        return batches

    def export(self, ids: list[str], n: str) -> bytes:
        """`export-episode-snips`: these episodes whole, rendered by loam's templates (snipd_export.templates)."""
        episode, snip = export.templates(n)
        return self._call("POST", f"{API}/export-episode-snips", {"episode_ids": ids, "episode_template": episode, "snip_template": snip},
                          timeout=EXPORT_TIMEOUT).content


# --- the sync's place --------------------------------------------------------------------------------------------------------


@dataclass
class State:
    """The source's cursor: the high-water mark (`after`), when the last whole listing was (`reconciled`), how many snips
    each episode had when loam last stored it whole (`counts`), the episodes the last whole listing missed (`missed`),
    a round under way: its batches still to export, each [id, count] (`todo`), the mark it moves to (`next`), and
    whether it's a reconcile (`full`), and what a snip's passage was when they were stored (`passage`)."""

    after: str | None = None
    reconciled: str | None = None
    counts: dict[str, int] = field(default_factory=dict)
    missed: list[str] = field(default_factory=list)
    todo: list[list[list]] = field(default_factory=list)
    next: str | None = None
    full: bool = False
    passage: str = "transcript"  # a cursor from an earlier version: stored as the default was

    @classmethod
    def load(cls, cursor: str | None) -> "State":
        try:
            raw = json.loads(cursor or "{}")
            return cls(**{k: raw[k] for k in cls.__dataclass_fields__ if k in raw}) if raw.get("v") == 1 else cls()
        except (ValueError, TypeError):
            return cls()

    def dump(self) -> str:
        return json.dumps({"v": 1, **self.__dict__}, separators=(",", ":"), sort_keys=True)


def _when(at: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(at) if at else None
    except ValueError:
        return None


def _later(a: str | None, b: str | None) -> bool:
    """`a` is after `b`, as instants when both read as one, else as Snipd's strings (ISO compares so)."""
    wa, wb = _when(a), _when(b)
    if wa is not None and wb is not None and (wa.tzinfo is None) == (wb.tzinfo is None):
        return wa > wb
    return (a or "") > (b or "")


LATEST = cmp_to_key(lambda a, b: 1 if _later(a, b) else -1 if _later(b, a) else 0)  # max(…, key=LATEST): the latest time


def _book(ep: export.Episode, total: int, passage: str) -> Book:
    """An episode as the shape's book: a podcast episode, its snips its highlights, in their time order. Snip only
    (`passage` "snip"): a snip with a note (the snip as you made it) is that, with no note, so none is marked as
    Snipd's AI's: you chose it; one without is its transcript (Snip.content), as ever."""

    def mark(s: export.Snip) -> Mark:
        snip = passage == "snip" and bool(s.note)
        return Mark(f"snip:{s.id}", s.note if snip else s.content, notes="" if snip else s.note, tags=s.tags, location=s.start,
                    location_type="time_offset", location_end=s.end, created_at=s.created, favorite=s.favorite, url=s.url,
                    notes_maybe_ai=bool(s.note) and not snip)

    marks = tuple(mark(s) for s in ep.snips)
    whole = len({s.id for s in ep.snips}) == total  # as many as the listing said: a snip gone from it is gone at Snipd
    return Book(WAY, f"episode:{ep.id}", ep.title or "Untitled episode", marks, author=ep.show or None, category="podcasts", origin=WAY,
                cover_url=ep.image, source_url=ep.url, published=ep.published, listing=Listing(None, None, "", NAME, whole=True) if whole else None)


# --- the kind ----------------------------------------------------------------------------------------------------------------


class Snipd:
    name = "snipd"
    capabilities = frozenset({"read"})
    item_type = "reading"
    sync_mode = "delta"  # its source holds no items: a pull brings none, and deletes none
    Config = SnipdConfig
    secret_fields = ()
    single = "its episodes are your library's, from the one Snipd account loam is signed in to"
    ways_in = frozenset({"pull"})
    signin = "held_login"
    shapes = frozenset({"document_with_highlights"})
    interval_s = 1800  # every 30 minutes; the whole listing once a day (RECONCILE)
    everyday_config = ("passage",)  # what a snip's passage is: its host is Snipd's, always (ADR 0061)
    run_timeout = 300  # seconds: BUDGET_S of exports, the one in flight (EXPORT_TIMEOUT), and its episodes under the library's lock
    about = ("Your Snipd snips, each episode in Highlights → Podcasts with its snips in time order, each linking to its moment;"
             " synced every 30 minutes, with what you change or delete in Snipd. loam signs in to Snipd itself, as Snipd’s Obsidian plugin does.")
    signin_script = "scripts/snipd-login.sh"

    @staticmethod
    def access(env, integration_id: int, refused: str | None = None) -> str:
        """The token loam holds (Ctx.login), remembered for redaction. AuthError without one: needs attention."""
        from loam import auth, logins  # logins imports the integrations' core, which imports this module

        with closing(env.connect()) as conn:
            found = logins.login(conn, auth.fernet(env.settings), logins.name(integration_id), integration_id)
        if not found or not isinstance(found[0].get("token"), str):
            raise core.AuthError(MISSING)
        logins.remember_all(found[0])
        if refused is not None and refused == found[0]["token"]:
            raise core.AuthError(REFUSED.format(status=401))
        return found[0]["token"]

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        return [SOURCE]  # one: your snips; its cursor is the sync's place

    def check(self, ctx: core.Ctx) -> list[tuple[bool, str]]:
        """Test: the listing, read with the token loam holds; counts only."""
        try:
            batches = Client(ctx.http, ctx.login(None)).listing(None)
        except core.IntegrationError as exc:
            return [(False, str(exc))]
        episodes = [e for b in batches for e in b]
        return [(True, f"Signed in to Snipd: {len(episodes):,} episodes with {sum(e.total for e in episodes):,} snips")]

    def pull(self, ctx: core.Ctx, source: core.SourceState, window: core.Window) -> core.PullResult:
        """A run of the sync (the module's doc): a round's listing if none is under way, then its exports for BUDGET_S."""
        if ctx.shelf is None:
            raise core.ConfigError("Snipd's episodes go into your library: only loam's server syncs them")
        state = State.load(source.cursor)
        if state.passage != ctx.config.passage:  # switched: a reconcile now, every episode it holds asked for again (-1,
            # a count no listing has), any round under way dropped (the reconcile's listing has its episodes too), and what
            # the last whole listing missed forgotten: this one, minutes later, must never confirm what the guard held back
            state.passage, state.todo, state.reconciled, state.missed = ctx.config.passage, [], None, []
            state.counts = {eid: -1 if n else 0 for eid, n in state.counts.items()}
        client = Client(ctx.http, ctx.login(None))
        if not state.todo:
            self._listing(ctx, client, state)
        n, started, progress, told, skipped = export.nonce(), _clock(), False, False, 0
        while state.todo and _clock() - started < BUDGET_S:
            batch = state.todo[0]
            ids = [eid for eid, _ in batch]
            try:
                episodes = export.read(client.export(ids, n), ids, n)
            except core.RetryableError as exc:  # keep what was brought (a 429 says how long to wait when nothing was)
                if not progress:
                    raise
                ctx.warn(f"{exc}; the rest comes next run")
                told = exc.retry_after is not None  # it said how long to wait: the rest at the interval, not in a minute
                break
            for eid, total in batch:
                ep = episodes.get(eid)
                if ep is None:  # Snipd left it out: a count no listing has (-1), so the next reconcile asks for it again,
                    skipped += 1  # and it's still one loam holds, marked if the listing drops it
                    state.counts[eid] = -1
                    continue
                ctx.shelf.bring(_book(ep, total, state.passage))
                state.counts[eid] = total
                if (got := len({s.id for s in ep.snips})) != total:
                    ctx.warn(f"“{ep.title or 'Untitled episode'}”: Snipd exported {got} of the {total} snips it lists;"
                             " a snip deleted in it isn't marked until the two agree")
            state.todo.pop(0)
            progress = True
        if skipped:
            ctx.warn(f"Snipd didn't export {skipped} episode{'s' if skipped != 1 else ''} loam asked for; asked for again at the next daily check")
        if not state.todo:  # the round is stored whole: the mark moves
            state.after, state.next = state.next or state.after, None
            if state.full:
                state.reconciled, state.full = ctx.now.isoformat(), False
        return core.PullResult(cursor=state.dump(), behind=bool(state.todo) and not told)

    def _listing(self, ctx: core.Ctx, client: Client, state: State) -> None:
        """A new round: the listing (whole once a day), what it says is gone, and the batches to export (`todo`)."""
        full = state.after is None or (_when(state.reconciled) is None) or ctx.now - _when(state.reconciled) >= RECONCILE
        batches = client.listing(None if full else state.after)
        listed = {e.id: e for b in batches for e in b}
        bad = [eid for eid in listed if not export.EPISODE_ID.match(eid)]
        if bad:
            raise core.Unreadable(f"{export.CHANGED} (an episode id loam can't send back)", code="changed")
        state.next = max((e.at for e in listed.values() if e.at), key=LATEST, default=None)
        if state.after and (state.next is None or _later(state.after, state.next)):
            state.next = state.after
        if full:
            held = set(state.counts)
            missing = held - set(listed)
            if held and (not listed or len(missing) > len(held) / 2) and not missing <= set(state.missed):
                gone, state.missed = missing & set(state.missed), sorted(missing)  # only what the last listing missed too
                ctx.warn(f"Snipd's listing left out {len(missing):,} of {len(held):,} episodes; loam marks them deleted only if the next one does too")
            else:
                gone, state.missed = missing, []
            for eid in sorted(gone):
                ctx.shelf.withdraw(WAY, f"episode:{eid}", NAME)
                state.counts.pop(eid, None)
        for e in listed.values():  # listed with no snips left: the listing says they're gone, no export needed
            if e.total == 0 and state.counts.get(e.id, 0) != 0:
                ctx.shelf.withdraw(WAY, f"episode:{e.id}", NAME)
            if e.total == 0:
                state.counts[e.id] = 0

        def due(e: Listed) -> bool:
            if e.total == 0:
                return False
            if not full or state.after is None:
                return True
            return state.counts.get(e.id) != e.total or e.at is None or _later(e.at, state.after)

        chosen = [[[e.id, e.total] for e in b if due(e)] for b in batches]
        state.todo = [b[i:i + EXPORT_MAX] for b in chosen for i in range(0, len(b), EXPORT_MAX)]
        state.full = full


# --- the sign-in: a pairing, as Outlook's device code is ---------------------------------------------------------------------


def the_integration(conn: sqlite3.Connection, create: bool = False) -> sqlite3.Row | None:
    """The Snipd source (one: `single`); with `create`, made if there's none: read, every 30 minutes, its source
    discovered, enabled once signed in."""
    from loam.integrations import store

    row = conn.execute("SELECT * FROM integration WHERE kind = ? ORDER BY id LIMIT 1", (Snipd.name,)).fetchone()
    if row is None and create:
        row = store.create_integration(conn, kind=Snipd.name, name=NAME, permission="read", default_tags=[], config={}, secret_refs={},
                                       interval_s=Snipd.interval_s)
    return row


def held(conn: sqlite3.Connection, fernet, integration_id: int) -> dict | None:
    """The sign-in loam holds, as `{at}` (when it was made; nothing secret), or None."""
    from loam import logins

    found = logins.login(conn, fernet, logins.name(integration_id), integration_id)
    return {"at": found[0].get("signed_in_at")} if found and found[0].get("token") else None


def _token(res) -> str | None:
    """The token in the pairing's answer; None while Snipd has none to give (the wait ended before you signed in)."""
    try:
        body = res.json()
    except ValueError:
        raise LoginError("Snipd's pairing answered something that isn't JSON; nothing was kept") from None
    token = body.get("token") if isinstance(body, dict) else None
    if token is None or token == "":
        return None
    if not isinstance(token, str) or not 8 <= len(token.strip()) <= TOKEN_MAX or not token.strip().isprintable() or any(c.isspace() for c in token.strip()):
        raise LoginError("Snipd's pairing answered a token loam can't use; nothing was kept")
    return token.strip()


def sign_in(env, conn: sqlite3.Connection, say: Callable[[str], None] = print, sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic, probe: bool = False) -> dict:
    """The pairing for the Snipd source (made if there's none): show the address, wait for you (PAIRING_S), keep the
    token, replacing any before it, and switch the source on. `{id, at}`, and with `probe` what docs/OPERATIONS.md J12's live
    checks ask of the pairing: how long each wait was held (`polls`), what the address answers once used (`again`) and
    whether the token it replaced still works (`old`). `env`: engine.Env."""
    from loam import auth, db, logins
    from loam.integrations import store
    from loam.secrets import remember_for

    row = the_integration(conn, create=True)
    iid, fernet = row["id"], auth.fernet(env.settings)
    pairing = str(uuid.UUID(bytes=secrets.token_bytes(16), version=4))  # a key until the token is collected
    remember_for(pairing, PAIRING_S + 3600)
    say(f"Open {SIGN_IN}?uuid={pairing} in a browser and sign in to Snipd within {PAIRING_S // 60} minutes."
        " The address is a key to your snips until you have: open it yourself, and share it with no one.")
    http, end, polls, token = core.HttpClient(env.transport), clock() + PAIRING_S, [], None
    while token is None:
        left = end - clock()
        if left <= 0:
            raise LoginError(f"you didn't sign in within {PAIRING_S // 60} minutes; run it again")
        began = clock()
        try:
            res = http.request("GET", f"{API}/auth?uuid={pairing}", headers={"Accept": "application/json"}, redirects=False,
                               timeout=min(POLL_S, max(left, 1.0)), own=(401, 403))
        except core.RetryableError as exc:  # held past POLL_S, unreachable, 5xx or 429: ask again, as told
            polls.append(round(clock() - began))
            sleep(max(PACE, core.wait_s(exc.retry_after) or 0.0))
            continue
        except core.ConfigError:
            raise LoginError("Snipd's pairing sent loam elsewhere, which it doesn't follow; nothing was kept") from None
        polls.append(round(clock() - began))
        if res.status_code != 200:
            raise LoginError(f"Snipd refused the pairing (HTTP {res.status_code}); run it again")
        token = _token(res)
        if token is None:
            sleep(PACE)
    before = logins.login(conn, fernet, logins.name(iid), iid)
    now = env.now()
    login = {"integration_id": iid, "token": token, "signed_in_at": now.isoformat()}
    logins.remember_all(login)
    with logins.holding(env.settings.db_path, logins.lock(iid)), db.write(conn):
        if conn.execute("SELECT 1 FROM integration WHERE id = ? AND kind = ?", (iid, Snipd.name)).fetchone() is None:
            raise LoginError("the Snipd source was deleted while you signed in; nothing was kept")
        logins.put(conn, fernet, logins.name(iid), login, now)
        conn.execute("UPDATE integration SET health = ?, consecutive_failures = 0, last_error = NULL, next_run_at = ? WHERE id = ? AND enabled = 1",
                     (store.HEALTH_OK, store.now_iso(now), iid))  # a stopped one (needs attention) back on its schedule, due now
    store.upsert_sources(conn, iid, [SOURCE])  # discovered, as Settings' Discover would (one added there may not be)
    store.update_integration(conn, iid, {"enabled": True})  # a new one on, and due at once
    out = {"id": iid, "at": login["signed_in_at"]}
    if probe:
        out["polls"] = polls
        out["again"] = _again(http, pairing, token)
        out["old"] = None if not before or before[0].get("token") in (None, token) else _works(http, before[0]["token"])
    return out


def _again(http: core.HttpClient, pairing: str, token: str) -> str:
    """What the pairing's address answers once its token was collected (a live check)."""
    time.sleep(PACE)
    try:
        res = http.request("GET", f"{API}/auth?uuid={pairing}", headers={"Accept": "application/json"}, redirects=False, timeout=15.0,
                           own=(401, 403))
    except core.IntegrationError as exc:
        return f"no answer within 15 s ({exc})"
    try:
        again = _token(res) if res.status_code == 200 else None
    except LoginError:
        again = None
    return (f"HTTP {res.status_code}" if res.status_code != 200 else "the same token again" if again == token
            else "another token" if again else "no token")


def _works(http: core.HttpClient, token: str) -> str:
    try:
        Client(http, token).listing(None)
    except core.AuthError:
        return "refused: a new sign-in ends the one before"
    except core.IntegrationError as exc:
        return f"unknown ({exc})"
    return "still works: a new sign-in doesn't end the one before"


# --- the live checks (docs/OPERATIONS.md J12): ADR 0036's open questions, answered with the token loam holds -------------------------


def _shape(value: str) -> str:
    """A value's form, without what it says: digits as 9, letters as a."""
    return "".join("9" if c.isdigit() else "a" if c.isalpha() else c for c in value[:60])


def live_check(env, conn: sqlite3.Connection, out: Callable[[str], None] = print, mark: str | None = None) -> int:
    """Prints what ADR 0036 left to check live, from Snipd's answers to the token loam holds: counts and forms only,
    never what your snips say. `mark`: the high-water mark a run before printed (did a deletion move it?). Exit code."""
    from loam import auth

    row = the_integration(conn)
    found = row and held(conn, auth.fernet(env.settings), row["id"])
    if not found:
        out(f"error: {MISSING}")
        return 1
    http = core.HttpClient(env.transport)
    client = Client(http, Snipd.access(env, row["id"]))
    days = (env.now() - datetime.fromisoformat(found["at"])).days if found["at"] else None
    try:
        batches = client.listing(None)
    except core.AuthError:
        out(f"token: Snipd refuses it now, {days} days after the sign-in: it lasted at most that long")
        return 1
    except core.IntegrationError as exc:
        out(f"error: {exc}")
        return 1
    episodes = [e for b in batches for e in b]
    out(f"token: works, {days} days after the sign-in: it lasts at least that long (revoke it where Snipd lists your connected apps)")
    out(f"listing: {len(episodes):,} episodes in {len(batches)} batches of at most {max((len(b) for b in batches), default=0)},"
        f" {sum(e.total for e in episodes):,} snips; {sum(1 for e in episodes if e.at is None)} without an update time")
    top = max((e.at for e in episodes if e.at), key=LATEST, default=None)
    out(f"high-water mark: {top}")
    if top:
        again = [e for b in client.listing(top) for e in b]
        out(f"listing after the mark: {len(again)} episodes (0: updated_after is strict; else those at the mark come again each round)")
    if mark is not None:
        out(f"a deletion moves the mark: {'yes' if top and _later(top, mark) else 'no'} (was {mark})")
    empty = [e for e in episodes if e.total == 0]
    out(f"episodes listed with no snips left: {len(empty)}")
    if empty:
        n = export.nonce()
        try:
            data = client.export([empty[0].id], n)
            got = export.read(data, [empty[0].id], n)
            out("exporting one with none left answers: " + (f"its file, with {len(got[empty[0].id].snips)} snips" if got else "no file for it"))
        except core.IntegrationError as exc:
            out(f"exporting one with none left answers: an error ({exc})")
    some = sorted((e for e in episodes if e.total), key=lambda e: e.total)[:1]
    if some:
        n = export.nonce()
        try:
            data = client.export([some[0].id], n)
            got = export.read(data, [some[0].id], n)
        except core.IntegrationError as exc:
            out(f"export with loam's template (snip_created_time included): refused ({exc})")
            return 1
        ep = got.get(some[0].id)
        if ep is None:
            out("export with loam's template: Snipd left the episode out")
            return 1
        raw = _forms(data, some[0].id, n)
        out("export with loam's template (snip_created_time included): accepted")
        out(f"snip_created_time looks like: {raw.get('snip_created_time', '?')!r}; loam reads it: {'yes' if all(s.created for s in ep.snips) else 'no'}")
        out(f"snip_start_time looks like: {raw.get('snip_start_time', '?')!r}; snip_tags: {raw.get('snip_tags', '?')!r}")
        out(f"episode_publish_date looks like: {raw.get('episode_publish_date', '?')!r}; loam reads it: {'yes' if ep.published else 'no'}")
        in_url = export.UUID.search((ep.url or "").lower())
        out(f"episode_id is the UUID in the episode's share URL: {'yes' if in_url and in_url.group(0) == ep.id.lower() else 'no'}"
            f" (the id looks like {_shape(ep.id)!r}, the link like {_shape(ep.url or '')!r})")
        out(f"its snips: {len(ep.snips)} exported, {some[0].total} listed; notes on {sum(1 for s in ep.snips if s.note)}")
    return 0


def _forms(data: bytes, episode_id: str, n: str) -> dict[str, str]:
    """The forms of an exported episode's first snip's values and its publish date (live_check). Read once already."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        text = zf.read(f"episodes/{episode_id}_full_content.md")[: export.MAX_FILE].decode("utf-8", "replace")
    out = {}
    for name in ("snip_created_time", "snip_start_time", "snip_tags", "episode_publish_date"):
        found = re.search(f"<<{name}:{n}>>(.*?)<</{name}:{n}>>", text, re.S)
        out[name] = _shape(found.group(1).strip()) if found else "?"
    return out
