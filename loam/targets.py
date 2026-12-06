"""Targets (out; ADR 0067): an address of yours that loam calls, signed, when something happens, so another tool
(Home Assistant, n8n, Zapier, a script) can react. Settings → Sources, yours alone: the routes are under /ui/api only,
never /api/v1, so no agent sees, makes or changes one.

- **Events:** each target takes one: `goal.done` (`goal_done`: a goal or an occurrence marked done, loam.goals) or
  `run.finished` (`run_finished`: loam.runs.end, `ok` or `failed`; and `stopped` where loam ends one, its agent paused
  or deleted or its chat stopped or deleted; every chat reply is a run). `briefing.sent` is gone.
- **Fields (SAMPLES):** what an event may send is its sample's fields, built from loam's own data and nothing
  else; each target keeps the ones you ticked (`fields_json`, by name, a nested one whole) and `record` trims each
  delivery to them, so its stored body, and every retry's bytes, are exactly those under the fixed frame (`type`,
  `timestamp`). A field added to SAMPLES later is sent by no target until it's ticked. A goal's notes and a run's
  summary go only when ticked, cut at CAP (`*_truncated` says so); a `#private` goal sends its title as "private", no
  notes, tags or parent's title, and a run raised to `private` its summary as "private". A chat run's summary is its
  reply, a chat message, so it's never sent. Never on offer: comments, attachments, a goal's colour, ceiling or copy,
  transcripts, what tools sent or got, and why a run was raised.
- **Filters (FILTERS):** which of its event's occurrences a target takes, checked in `record`, in the change's write: a
  goal by its tags (keys) and its assignee (an agent's id), a run by its agent and its outcome. Each is a list any one of
  which matches; one left out (empty) matches all. A `#private` goal's tags match no tag filter (loam sends them empty).
- **Delivery:** `record` writes a `webhook_delivery` row for each target that takes the event, in the caller's write: a
  change rolled back sends nothing, and a crash loses nothing. The scheduler sends what's due (`deliver`), one at a time,
  at least once: a receiver deduplicates on `webhook-id`, the row's ULID, the same on every try. Order isn't kept.
- **Signing:** Standard Webhooks (`sign`): `webhook-id`, `webhook-timestamp` (the try's) and `webhook-signature:
  v1,<base64 HMAC-SHA256 of id.timestamp.body>`, under the target's own `whsec_` secret of 32 random bytes. Shown once
  when it's made or replaced; replaced at once, with no overlap.
- **Retries:** a network error, a timeout, 408, 429 (its Retry-After honoured, up to the last step) and 5xx are tried
  again after RETRIES, each ±JITTER. Any other answer that isn't 2xx (a 3xx too: no redirect is followed), an address
  loam refuses, or the last retry failing drops the delivery, and the target needs attention until one goes through.
- **One try:** TOTAL_S in all, through reading_images._pinned (resolved by loam, every address checked, connected to the
  checked one with the real name for TLS, no proxy, no cookies). The status is all loam takes from the answer: none of
  its body is read (within the issue's "at most 1 KB"), so none is kept or shown. A delivery done keeps its status and
  times only, for KEEP.
- **Addresses (`refusal`):** https and public addresses, on any port. With "This is on my own network" on, also the
  private ranges (OWN_NETWORK) and plain http to them. Never, whatever the switch: loopback, link-local (cloud metadata
  too, and METADATA), unspecified, multicast, and the networks loam's own container is attached to (`attached`, from the kernel's
  routes), where its neighbours are (Infisical, the orchestrator, Honcho), under any name.
- **Write-only:** the address and the secret are sealed (secrets.Stored, each under a label of its own, ADR 0061), and
  only the address's host is shown or logged. Adding a target, a new address, switch, event, filters or fields, and a new secret
  each take a fresh 6-digit code (ADR 0061's gate: asked first, claimed in the write, audited in destination_log under loam's
  own id, by host); a name, pausing and deleting don't.
- **Send a test** posts the event as the form shapes it, with the sample's values and `"test": true`, to an address
  before it's saved (signed with a throwaway secret: the target's doesn't exist yet), or to a saved target with its own,
  and says what happened in plain words. No code: it sends none of your data, never takes the switch from the request (a
  new address is tested as without it, a saved one as it was saved with the code), and TESTS limits it.
"""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import random
import sqlite3
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from loam import auth, db, goals, levels, reading_images, secrets, secrets_api, share, tags
from loam.errors import NotFound
from loam.goals import new_ulid, now_iso
from loam.http import ApiError, get_db
from loam.integrations import core

log = logging.getLogger("loam")

EVENTS = ("goal.done", "run.finished")
# What each event's targets may filter by, and so the facts `record` is told: a goal's tag keys and assignee (an
# agent's id), a run's agent (its id) and outcome.
FILTERS = {"goal.done": ("tags", "assignees"), "run.finished": ("agents", "outcomes")}
# What each event may send, as Settings shows it and Send a test posts it: every field on offer, in a delivery's
# order, with a sample value. A `*_truncated` goes with its own field, so it's no field on offer by itself.
SAMPLES = {
    "goal.done": {
        "goal_id": "01JABCDEFGHJKMNPQRSTVWXYZ0", "title": "Book the room", "horizon": "day", "done_date": "2026-12-05",
        "period_start": "2026-12-05", "period_end": "2026-12-05", "start_time": "09:00", "end_time": "09:30", "tags": ["home", "admin"],
        "assignee": "Clipper", "assignee_id": 7, "parent": {"goal_id": "01JXYZABCDEFGHJKMNPQRSTVW0", "title": "Move house", "horizon": "month"},
        "progress": {"done": 3, "total": 3}, "recurring": True, "occurrence_date": "2026-12-05", "comment_count": 2, "attachment_count": 1,
        "notes": "Ask for the corner room, the one with the window.", "notes_truncated": False},
    "run.finished": {
        "run_id": 4812, "agent_id": 7, "agent": "Clipper", "outcome": "ok", "trigger": "inbox", "started_at": "2026-12-05T07:58:12.000Z",
        "ended_at": "2026-12-05T08:00:00.000Z", "duration_s": 108, "exit_code": 0, "cost_usd": 0.42, "level": "restricted", "agent_version": 12,
        "skills": ["triage", "filing"], "tools": ["create_goal", "write_note"], "summary": "Filed 3 articles under Reading.",
        "summary_truncated": False},
}
FIELDS = {event: tuple(k for k in sample if not k.endswith("_truncated")) for event, sample in SAMPLES.items()}
# The fields a target starts with, ticked: what each event sent earlier, so a target made before keeps them (0139)
TICKED = {"goal.done": ("goal_id", "title", "horizon", "done_date"), "run.finished": ("run_id", "agent_id", "agent", "outcome")}
SAMPLE_AT = "2026-12-05T08:00:00.000Z"  # the sample's timestamp, as Settings shows it; Send a test's is the real one
CAP = 4000  # characters of a goal's notes or a run's summary a delivery takes, at most
RETRIES = (60, 300, 1800, 7200, 21_600, 43_200)  # seconds after each failed try: 1 min, 5 min, 30 min, 2 h, 6 h, 12 h
JITTER = 0.1  # each wait ±10 %, so deliveries that failed together don't all come back together
TOTAL_S = 10.0  # one try, connecting and all
KEEP = timedelta(days=30)
BATCH = 50  # deliveries one pass tries, at most: the next tick takes the rest
OWN_NETWORK = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7"))
# The cloud's metadata services that sit inside OWN_NETWORK, so the switch alone would let them through: AWS's IPv6 one
# and Alibaba's. 169.254.169.254 and its kin are link-local, refused anyway.
METADATA = tuple(ipaddress.ip_address(a) for a in ("fd00:ec2::254", "100.100.100.200"))
ROUTES = ("/proc/net/route", "/proc/net/ipv6_route")
TESTS = share.Limiter(10)  # Send a test, per session, a minute: it calls out, so a stolen session can't sweep addresses with it
CODE_SAID = "Where loam sends your events needs the 6-digit code your authenticator app shows now."

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


# --- what goes out ------------------------------------------------------------------------------------------------


def taken(conn: sqlite3.Connection, event: str) -> bool:
    """Whether any target that's on takes `event`: else its body isn't built, so nothing of it can fail the change."""
    return conn.execute("SELECT 1 FROM webhook_target WHERE enabled = 1 AND event = ? LIMIT 1", (event,)).fetchone() is not None


def record(conn: sqlite3.Connection, event: str, data: dict, facts: dict[str, list]) -> None:
    """In the caller's write, so it commits or rolls back with the change it reports: a delivery of `event` for each
    target that's on, takes it, and whose filters match its `facts` (one list for each of FILTERS[event]), due now, its
    body `data` (every field on offer) trimmed to the target's own fields. A target whose filters don't match gets
    nothing. The body is stored as it's sent, so every try sends the same bytes."""
    assert conn.in_transaction, "a delivery is written in the write that makes the change it reports"
    assert set(facts) == set(FILTERS[event]), "an event's facts are what its targets filter by"
    takers = [t for t in conn.execute("SELECT id, filters_json, fields_json FROM webhook_target WHERE enabled = 1 AND event = ?", (event,))
              if matches(json.loads(t["filters_json"]), facts)]
    now = now_iso()
    for t in takers:
        conn.execute("INSERT INTO webhook_delivery (target_id, msg_id, event, body, created_at, next_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (t["id"], new_ulid(), event, framed(event, now, data, json.loads(t["fields_json"])), now, now))


def matches(filters: dict[str, list], facts: dict[str, list]) -> bool:
    """Whether an event with `facts` passes a target's `filters`: each filter that's set has one of its values among the
    facts'. A filter left out or empty matches all; one the event has no facts for (stored, but not its own) matches
    nothing."""
    return all(set(want) & set(facts.get(k, ())) for k, want in filters.items() if want)


def trim(event: str, data: dict, kept: Sequence[str]) -> dict:
    """`data` with only the fields `kept` that `event` offers, in its own order; a `*_truncated` with its field."""
    keep = set(kept) & set(FIELDS[event])
    return {k: v for k, v in data.items() if k.removesuffix("_truncated") in keep}


def framed(event: str, timestamp: str, data: dict, kept: Sequence[str], test: bool = False) -> str:
    """A delivery's body: the fixed frame (`type`, `"test": true` for Send a test's, `timestamp`) and the kept fields."""
    return json.dumps({"type": event, **({"test": True} if test else {}), "timestamp": timestamp, "data": trim(event, data, kept)},
                      separators=(",", ":"))


def capped(name: str, text: str | None) -> dict:
    """A long text field: its first CAP characters, and whether it was cut."""
    return {name: None if text is None else text[:CAP], f"{name}_truncated": text is not None and len(text) > CAP}


def goal_done(conn: sqlite3.Connection, goal_id: str) -> None:
    """`goal.done` for a goal or an occurrence marked done (loam.goals._done), in that write: every field on offer, from
    the goal as the API reads it. A `#private` goal sends its title as "private", no notes, no tags and its parent's
    title as null, and its tags match no tag filter (a `#private` parent's subgoals are all `#private`: goals.mark). An
    occurrence's tags are its series'. Nothing is built when no target takes it (`taken`)."""
    if not taken(conn, "goal.done"):
        return
    g = goals.find(conn, goal_id)
    j = goals.to_json(conn, g)
    private = goals.is_private(conn, g["id"])
    keys = [] if private else [r[0] for r in conn.execute("SELECT t.key FROM goal_tag gt JOIN tag t ON t.id = gt.tag_id WHERE gt.goal_id = ?",
                                                          (g.get("_segment") or g["id"],))]
    up = j["parent"]
    data = {"goal_id": j["id"], "title": "private" if private else j["title"], "horizon": j["horizon"], "done_date": j["done_date"],
            "period_start": j["period_start"], "period_end": j["period_end"], "start_time": j["start_time"], "end_time": j["end_time"],
            "tags": [] if private else j["tags"], "assignee": j["assignee"], "assignee_id": j["assignee_id"],
            "parent": up and {"goal_id": up["id"], "title": None if private else up["title"], "horizon": up["horizon"]},
            "progress": j["progress"], "recurring": j["recurring"], "occurrence_date": j["occurrence_date"], "comment_count": j["comment_count"],
            "attachment_count": j["attachment_count"], **capped("notes", None if private else j["notes_md"])}
    record(conn, "goal.done", data, {"tags": keys, "assignees": [] if j["assignee_id"] is None else [j["assignee_id"]]})


def run_finished(conn: sqlite3.Connection, run_id: int, outcome: str) -> None:
    """`run.finished` for a run that ended: `ok` or `failed` as its runner said (runs.end), or `stopped` by loam (paused,
    deleted, or its chat stopped or deleted), in the write that ended it: every field on offer, the tools and skills by
    name only. A run raised to `private` sends its summary as "private"; a chat run's summary is its reply, a chat
    message, so it sends none. Nothing is built when no target takes it (`taken`)."""
    if not taken(conn, "run.finished"):
        return
    run = conn.execute("SELECT r.*, a.name AS agent FROM agent_run r LEFT JOIN agent a ON a.id = r.agent_id WHERE r.id = ?", (run_id,)).fetchone()
    level = levels.LEVELS[run["level"]]
    started, ended = (datetime.fromisoformat(run[k]) if run[k] else None for k in ("started_at", "ended_at"))
    summary = "private" if level == "private" else None if run["trigger"] == "chat" else run["summary"]
    data = {"run_id": run_id, "agent_id": run["agent_id"], "agent": run["agent"], "outcome": outcome, "trigger": run["trigger"],
            "started_at": run["started_at"], "ended_at": run["ended_at"],
            "duration_s": round((ended - started).total_seconds()) if started and ended else None, "exit_code": run["exit_code"],
            "cost_usd": run["cost_usd"], "level": level, "agent_version": run["version"],
            "skills": [x["name"] for x in json.loads(run["skills_json"])], "tools": [x["name"] for x in json.loads(run["tools_json"] or "[]")],
            **capped("summary", summary)}
    record(conn, "run.finished", data, {"agents": [run["agent_id"]], "outcomes": [outcome]})


def new_secret() -> str:
    return "whsec_" + base64.b64encode(os.urandom(32)).decode()


def sign(secret: str, msg_id: str, timestamp: str, body: bytes) -> str:
    """Standard Webhooks' `webhook-signature`: v1, then the base64 HMAC-SHA256 of id.timestamp.body under the secret's
    bytes (what follows `whsec_`, base64)."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    return "v1," + base64.b64encode(hmac.new(key, f"{msg_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()).decode()


# --- which addresses loam calls -----------------------------------------------------------------------------------


def attached(routes: str, routes6: str) -> list[Network]:
    """The networks loam's container is attached to, from the kernel's routing tables (the text of ROUTES): every route
    with no gateway but a default one. IPv4's are in this machine's byte order, IPv6's in the network's."""
    nets: list[Network] = []
    for line in routes.splitlines()[1:]:
        f = line.split()
        if len(f) >= 8 and int(f[2], 16) == 0 and int(f[7], 16) != 0:
            address, mask = (ipaddress.IPv4Address(int.from_bytes(bytes.fromhex(h), sys.byteorder)) for h in (f[1], f[7]))
            nets.append(ipaddress.ip_network(f"{address}/{mask}", strict=False))
    for line in routes6.splitlines():
        f = line.split()
        if len(f) >= 10 and int(f[1], 16) > 0 and int(f[4], 16) == 0:
            nets.append(ipaddress.ip_network((ipaddress.IPv6Address(bytes.fromhex(f[0])), int(f[1], 16)), strict=False))
    return nets


def own_networks() -> list[Network]:
    """`attached`, as the kernel says now: a network joined since (scripts/keep-networks.sh) counts at once. None where
    there are no such files (not Linux)."""
    texts = []
    for path in ROUTES:
        try:
            texts.append(Path(path).read_text())
        except OSError:
            texts.append("")
    return attached(*texts)


def refusal(address: str, host: str, own_network: bool, plain: bool, own: Sequence[Network]) -> str | None:
    """Why loam won't call `address` (what `host` resolved to) for a target, in plain words, or None. `plain`: the address
    is http://; `own`: loam's own networks (`own_networks`)."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip in METADATA or any(ip in n for n in own):
        return f"{host} is an address loam never calls (loam itself, its own network or the cloud's metadata)."
    if any(ip in n for n in OWN_NETWORK):
        return None if own_network else f"{host} is on a private network. If it's on your own network, switch that on."
    if not reading_images.public(str(ip)):
        return f"{host} isn't an address loam calls."
    return f"{host} is on the internet, where loam calls https:// only." if plain else None


@dataclass(frozen=True)
class Answer:
    """How one try went: the HTTP status (None when none came), in plain words, whether it's worth another try, and the
    seconds a 429 asked to wait, when it said."""

    status: int | None
    said: str
    again: bool
    wait: float | None = None

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300


async def attempt(url: str, own_network: bool, secret: str, msg_id: str, body: bytes, name: str, *,
                  transport: httpx.AsyncBaseTransport | None = None, resolve: reading_images.Resolve = reading_images.system_resolve) -> Answer:
    """POST `body` to the target once, signed, by the rules in the module docstring. Never raises for the target's
    sake: what happened comes back as an Answer, in words that name its host, never its address."""
    try:
        target = httpx.URL(url)
        host = target.host or "that address"
    except (httpx.InvalidURL, ValueError):
        return Answer(None, "That isn't an address loam can call.", False)
    own, plain = own_networks(), target.scheme == "http"
    stamp = str(int(time.time()))
    headers = {"Content-Type": "application/json", "Accept-Encoding": "identity", "webhook-id": msg_id, "webhook-timestamp": stamp,
               "webhook-signature": sign(secret, msg_id, stamp, body)}
    try:
        async with asyncio.timeout(TOTAL_S):
            async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(TOTAL_S),
                                         limits=httpx.Limits(max_keepalive_connections=0)) as client:
                async with reading_images._pinned(client, target, resolve, "POST", headers, body, ports=None,
                                                  refuse=lambda a: refusal(a, host, own_network, plain, own)) as res:
                    status = res.status_code
                    wait = core.retry_after(res.headers.get("retry-after")) if status == 429 else None
    except reading_images.Refused as exc:
        return Answer(None, str(exc) if str(exc).startswith(host) else f"{host} isn't an address loam calls.", False)
    except reading_images.Failed:
        return Answer(None, f"loam couldn't reach {host}. Check the address, and that it's on.", True)
    except (TimeoutError, httpx.TimeoutException):
        return Answer(None, f"{host} didn't answer within {TOTAL_S:g} seconds.", True)
    except httpx.HTTPError:
        return Answer(None, f"The connection to {host} broke off.", True)
    if 200 <= status < 300:
        return Answer(status, f"{name} answered {status}: it works.", False)
    if 300 <= status < 400:
        return Answer(status, f"{name} answered {status}, a redirect, which loam doesn't follow. Use the address it leads to.", False)
    if status in (408, 429) or status >= 500:
        return Answer(status, f"{name} answered {status}: a problem on its side.", True, wait)
    return Answer(status, f"{name} answered {status}: check the address.", False)


def next_wait(tries: int, asked: float | None = None, jitter: Callable[[float, float], float] = random.uniform) -> float | None:
    """Seconds to the next try after `tries` failed ones, or None when that was the last: RETRIES' step ±JITTER, or what
    a 429 asked if that's longer, up to the last step."""
    if tries > len(RETRIES):
        return None
    return max(RETRIES[tries - 1] * jitter(1 - JITTER, 1 + JITTER), min(asked or 0, RETRIES[-1]))


# --- sending (the scheduler) --------------------------------------------------------------------------------------


def _label(target_id: int, what: str) -> str:
    """A sealed value's label (its associated data, secrets.Stored): its own, never a stored secret's name."""
    return f"webhook_target {target_id} {what}"


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


async def deliver(env) -> int:
    """One pass of the scheduler's (loam.integrations.scheduler): each due delivery of a target that's on, in turn, its
    outcome written before the next. How many were tried. `env`: loam.integrations.engine.Env."""
    stored = env.secrets.stored
    if not isinstance(stored, secrets.Stored):
        return 0
    due = await asyncio.to_thread(_due, env, _iso(env.now()))
    for row in due:
        try:
            answer = await _send(env, stored, row)
        except Exception:  # one delivery loam can't send mustn't hold up the rest: it's dropped, and its target says so
            log.exception("Target %s at %s: delivery %s", row["target_id"], row["host"], row["id"])
            answer = Answer(None, f"loam ran into an error of its own sending to {row['host']}.", False)
        await asyncio.to_thread(_settle, env, row, answer)
    return len(due)


async def _send(env, stored: secrets.Stored, row: sqlite3.Row) -> Answer:
    try:
        url, key = (stored.open(_label(row["target_id"], w), row[f"{w}_enc"]) for w in ("url", "secret"))
    except secrets.SecretError:
        return Answer(None, f"loam can't read {row['host']}'s address with its key now. Save the address again.", False)
    secrets.remember(url)
    secrets.remember(key)
    return await attempt(url, bool(row["own_network"]), key, row["msg_id"], row["body"].encode(), row["name"],
                         transport=env.web_transport, resolve=env.web_resolve or reading_images.system_resolve)


def _due(env, now: str) -> list[sqlite3.Row]:
    with closing(env.connect()) as conn:
        return conn.execute("SELECT d.*, t.name, t.host, t.url_enc, t.secret_enc, t.own_network FROM webhook_delivery d"
                            " JOIN webhook_target t ON t.id = d.target_id WHERE d.status = 'pending' AND d.next_at <= ? AND t.enabled = 1"
                            " ORDER BY d.next_at, d.id LIMIT ?", (now, BATCH)).fetchall()


def _settle(env, row: sqlite3.Row, answer: Answer) -> None:
    """The try's outcome: delivered, tried again later, or dropped, its target then needing attention. A delivery done
    keeps no body. One whose target was deleted meanwhile is gone with it."""
    tries, now = row["tries"] + 1, env.now()
    wait = next_wait(tries, answer.wait) if answer.again else None
    status = "delivered" if answer.ok else "pending" if wait is not None else "dropped"
    with closing(env.connect()) as conn, db.write(conn):
        if status == "pending":
            conn.execute("UPDATE webhook_delivery SET tries = ?, answer = ?, next_at = ? WHERE id = ? AND status = 'pending'",
                         (tries, answer.status, _iso(now + timedelta(seconds=wait)), row["id"]))
            return
        conn.execute("UPDATE webhook_delivery SET status = ?, tries = ?, answer = ?, body = NULL, next_at = NULL, done_at = ? WHERE id = ?"
                     " AND status = 'pending'", (status, tries, answer.status, _iso(now), row["id"]))
        why = f"{answer.said} loam dropped a {row['event']} event after {tries} {'try' if tries == 1 else 'tries'}."
        conn.execute("UPDATE webhook_target SET health = ?, last_error = ? WHERE id = ?",
                     ("ok", None, row["target_id"]) if answer.ok else ("needs_attention", why, row["target_id"]))
    if status == "dropped":
        log.warning("Target %s at %s: %s", row["target_id"], row["host"], why)


def purge(conn: sqlite3.Connection, now: datetime) -> None:
    """Deliveries past KEEP (the daily purge), a pending one too: its target was paused all that while."""
    with db.write(conn):
        conn.execute("DELETE FROM webhook_delivery WHERE created_at < ?", (_iso(now - KEEP),))


# --- Settings → Sources (yours alone) -----------------------------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Url = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2000, pattern=r"(?i)^https?://")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Event = Literal["goal.done", "run.finished"]
Ids = Annotated[list[int], Field(max_length=100)]  # staff-engineer: a filter longer than any list of agents is a mistake
Kept = Annotated[list[Annotated[str, StringConstraints(max_length=40)]], Field(max_length=40)]  # field names (FIELDS)


class Filters(BaseModel):
    """Which of its event's occurrences a target takes (FILTERS): any one of each list; an empty one matches all. An
    agent's id that's gone matches nothing more (ids are never reused), and is kept until you untick it."""

    model_config = ConfigDict(extra="forbid")
    tags: Annotated[list[Name], Field(max_length=100)] = []
    assignees: Ids = []
    agents: Ids = []
    outcomes: Annotated[list[Literal["ok", "failed", "stopped"]], Field(max_length=3)] = []


class TargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    url: Url
    own_network: bool = False
    event: Event
    filters: Filters = Field(default_factory=Filters)
    fields: Kept | None = None  # none given: TICKED
    code: auth.Code = ""


class TargetPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    url: Url | None = None  # a new address: the code, whatever it is (comparing it with the saved one would tell a guess)
    own_network: bool | None = None
    event: Event | None = None  # another event: its filters as given, or none
    filters: Filters | None = None
    fields: Kept | None = None  # another event without them: its TICKED
    enabled: bool | None = None
    code: auth.Code = ""


class NewSecret(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: auth.Code = ""


class Ping(BaseModel):
    """An address before it's saved (`url`): public and https only, as without the switch. Or a saved target
    (`target_id`): its own address, as its own switch says. Never the switch from here: that takes the code. The
    shape to post, as the form has it before it's saved: `event` (a saved target's own when left out) and `fields`
    (left out: a saved target's own for its own event, else TICKED)."""

    model_config = ConfigDict(extra="forbid")
    url: Url | None = None
    target_id: int | None = None
    name: Name | None = None
    event: Event | None = None
    fields: Kept | None = None


def _stored(request: Request) -> secrets.Stored:
    return secrets_api._store(request).stored


def _host(url: str, own_network: bool) -> str:
    """The address's host, once it's one a target may have: 422 in words otherwise. Where it resolves is checked at
    every try."""
    try:
        parsed = httpx.URL(url)
        host = parsed.host
    except (httpx.InvalidURL, ValueError):
        host, parsed = "", None
    if parsed is None or not host or parsed.userinfo:
        raise ApiError(422, "invalid", "That isn't an address loam can call: http:// or https://, a host, and no name or password in it")
    if parsed.scheme == "http" and not own_network:
        raise ApiError(422, "invalid", "Plain http:// works only on your own network: use https://, or switch on “This is on my own network”")
    return host


def _filters(event: str, given: Filters) -> str:
    """The filters as stored: the event's own (FILTERS), each sorted once, the empty ones left out, tags by key. 422 for
    another event's, or a tag that can't be one."""
    lists = given.model_dump()
    if other := [k for k, v in lists.items() if v and k not in FILTERS[event]]:
        raise ApiError(422, "invalid", f"{event} is filtered by {' and '.join(FILTERS[event])}, not {' or '.join(other)}")
    lists["tags"] = [tags.key(tags.clean(t)) for t in lists["tags"]]
    return json.dumps({k: sorted(set(lists[k])) for k in FILTERS[event] if lists[k]})


def _fields(event: str, given: Sequence[str]) -> list[str]:
    """The fields as stored: the event's own (FIELDS), in its order, each once. 422 for one it doesn't offer."""
    if other := sorted(set(given) - set(FIELDS[event])):
        raise ApiError(422, "invalid", f"{event} doesn't send {' or '.join(other)}")
    return [f for f in FIELDS[event] if f in given]


def _get(conn: sqlite3.Connection, target_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM webhook_target WHERE id = ?", (target_id,)).fetchone()
    if row is None:
        raise NotFound("No such target")
    return row


def target_json(row: sqlite3.Row) -> dict:
    """A target as Settings shows it: its host, never its address or secret."""
    return {"id": row["id"], "name": row["name"], "host": row["host"], "own_network": bool(row["own_network"]),
            "event": row["event"], "filters": json.loads(row["filters_json"]), "fields": json.loads(row["fields_json"]),
            "enabled": bool(row["enabled"]), "health": row["health"],
            "last_error": row["last_error"], "created_at": row["created_at"], "modified_at": row["modified_at"]}


def _audit(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, host: str, action: str, fields: list[str]) -> None:
    """In the change's write: destination_log under loam's own id, by host and field names, never an address or secret."""
    secrets.audit_destination(conn, levels.OWN_ID, host, action, fields, auth.client_ip(request), session["id_hash"][:16])


def _log(host: str, action: str, fields: list[str], ip: str | None) -> None:
    """Once the change committed: what changed, by host and field names."""
    log.warning("Target at %s %s with a 6-digit code: %s (ip=%s)", host, action, ", ".join(fields), ip)


@owner_router.get("/targets")
def list_targets(conn: Conn) -> dict:
    """Your targets, and each event's sample body (every field on offer) and the fields a target starts with."""
    return {"targets": [target_json(r) for r in conn.execute("SELECT * FROM webhook_target ORDER BY id")],
            "events": {e: {"sample": {"type": e, "timestamp": SAMPLE_AT, "data": SAMPLES[e]}, "ticked": TICKED[e]} for e in EVENTS}}


@owner_router.post("/targets", status_code=201)
def create_target(body: TargetIn, session: auth.Session, request: Request, conn: Conn) -> dict:
    """A new target, for a fresh code: its secret is in this answer, and never again."""
    stored, host, filters = _stored(request), _host(body.url, body.own_network), _filters(body.event, body.filters)
    kept = TICKED[body.event] if body.fields is None else _fields(body.event, body.fields)
    step = auth.code_if_needed(conn, request, body.code, True, "A new target", CODE_SAID)
    secret, now = new_secret(), now_iso()
    with db.write(conn):
        auth.claim_step(conn, step)
        tid = conn.execute("INSERT INTO webhook_target (name, host, url_enc, secret_enc, own_network, event, filters_json, fields_json, created_at,"
                           " modified_at) VALUES (?, ?, '', '', ?, ?, ?, ?, ?, ?) RETURNING id",
                           (body.name, host, int(body.own_network), body.event, filters, json.dumps(list(kept)), now, now)).fetchone()[0]
        conn.execute("UPDATE webhook_target SET url_enc = ?, secret_enc = ? WHERE id = ?",
                     (stored.seal(_label(tid, "url"), body.url), stored.seal(_label(tid, "secret"), secret), tid))
        secrets.remember(body.url)  # only now, the change accepted, as Settings → Secrets does
        secrets.remember(secret)
        fields = [f"targets.{tid}.{f}" for f in ("url", "own_network", "event", "filters", "fields", "secret")]
        _audit(conn, request, session, host, "created", fields)
    _log(host, "created", fields, auth.client_ip(request))
    return target_json(_get(conn, tid)) | {"secret": secret}


@owner_router.patch("/targets/{target_id}")
def patch_target(target_id: int, body: TargetPatch, session: auth.Session, request: Request, conn: Conn) -> dict:
    """A name and on or off are free; a new address, switch, event, filters or fields take a fresh code, worked out
    again in the write from the row as it is then. Another event without filters has none, and without fields its
    TICKED."""
    stored = _stored(request)
    row = _get(conn, target_id)
    own_network = bool(row["own_network"]) if body.own_network is None else body.own_network
    if body.url is not None:
        host = _host(body.url, own_network)
    else:
        host = row["host"]
        if not own_network and row["own_network"]:  # switched off: its saved address must do without it, as a new one would
            try:
                _host(stored.open(_label(target_id, "url"), row["url_enc"]), False)
            except secrets.SecretError:
                raise ApiError(409, "unreadable", f"loam can't read {host}'s address with its key now. Save the address again") from None

    def shape(now: sqlite3.Row) -> tuple[str | None, str, list[str]]:
        """Its event, filters (as stored) and fields once changed."""
        event = body.event or now["event"]
        same = event == now["event"]
        if event is None:
            if body.filters is not None or body.fields is not None:
                raise ApiError(422, "invalid", "Choose an event for it first")
            return None, now["filters_json"], json.loads(now["fields_json"])
        filters = _filters(event, body.filters) if body.filters is not None else now["filters_json"] if same else "{}"
        kept = _fields(event, body.fields) if body.fields is not None else json.loads(now["fields_json"]) if same else list(TICKED[event])
        return event, filters, kept

    def gated(now: sqlite3.Row) -> list[str]:
        event, filters, kept = shape(now)
        return [f for f, changed in (("url", body.url is not None), ("own_network", body.own_network not in (None, bool(now["own_network"]))),
                                     ("event", event != now["event"]), ("filters", filters != now["filters_json"]),
                                     ("fields", kept != json.loads(now["fields_json"]))) if changed]

    step = auth.code_if_needed(conn, request, body.code, bool(gated(row)), f"A change of target {target_id}", CODE_SAID)
    with db.write(conn):
        now = _get(conn, target_id)
        fields = gated(now)
        auth.claim_if_needed(conn, step, bool(fields), CODE_SAID)
        sets: dict = {k: v for k, v in (("name", body.name), ("enabled", None if body.enabled is None else int(body.enabled))) if v is not None}
        if "url" in fields:
            sets |= {"url_enc": stored.seal(_label(target_id, "url"), body.url), "host": host}
            secrets.remember(body.url)
        if "own_network" in fields:
            sets["own_network"] = int(body.own_network)
        if {"event", "filters", "fields"} & set(fields):
            event, sets["filters_json"], kept = shape(now)
            sets |= {"event": event, "fields_json": json.dumps(kept)}
        # where it goes changed (as an integration's config), or it has an event again (briefing.sent's gone): afresh
        if {"url", "own_network"} & set(fields) or ("event" in fields and now["event"] is None):
            sets |= {"health": "ok", "last_error": None}
        if sets:
            conn.execute(f"UPDATE webhook_target SET {', '.join(f'{k} = ?' for k in sets)}, modified_at = ? WHERE id = ?",
                         (*sets.values(), now_iso(), target_id))
        fields = [f"targets.{target_id}.{f}" for f in fields]
        if fields:
            _audit(conn, request, session, host, "changed", fields)
    if fields:
        _log(host, "changed", fields, auth.client_ip(request))
    return target_json(_get(conn, target_id))


@owner_router.post("/targets/{target_id}/secret")
def new_target_secret(target_id: int, body: NewSecret, session: auth.Session, request: Request, conn: Conn) -> dict:
    """A new signing secret, for a fresh code, in this answer only: the old one stops at once, for what's pending too."""
    stored = _stored(request)
    _get(conn, target_id)
    step = auth.code_if_needed(conn, request, body.code, True, f"A new secret for target {target_id}", CODE_SAID)
    secret = new_secret()
    with db.write(conn):
        row = _get(conn, target_id)
        auth.claim_step(conn, step)
        conn.execute("UPDATE webhook_target SET secret_enc = ?, modified_at = ? WHERE id = ?",
                     (stored.seal(_label(target_id, "secret"), secret), now_iso(), target_id))
        secrets.remember(secret)
        _audit(conn, request, session, row["host"], "changed", [f"targets.{target_id}.secret"])
    _log(row["host"], "changed", [f"targets.{target_id}.secret"], auth.client_ip(request))
    return {"secret": secret}


@owner_router.delete("/targets/{target_id}", status_code=204)
def delete_target(target_id: int, conn: Conn) -> Response:
    """Gone, with its deliveries: no code, as it sends nothing anywhere."""
    with db.write(conn):
        row = _get(conn, target_id)
        conn.execute("DELETE FROM webhook_target WHERE id = ?", (target_id,))
    log.info("Target %s (%s) deleted", target_id, row["host"])
    return Response(status_code=204)


@owner_router.get("/targets/{target_id}/deliveries")
def list_deliveries(target_id: int, conn: Conn) -> dict:
    """Its last 50 deliveries: the event, how it went and when, never what was sent or answered."""
    _get(conn, target_id)
    rows = conn.execute("SELECT id, event, status, tries, answer, created_at, next_at, done_at FROM webhook_delivery WHERE target_id = ?"
                        " ORDER BY id DESC LIMIT 50", (target_id,))
    return {"deliveries": [dict(r) for r in rows]}


@owner_router.post("/targets/test")
def send_test(body: Ping, session: auth.Session, request: Request, conn: Conn) -> dict:
    """The event as shaped (Ping), with the sample's values and `"test": true`, and what happened in plain words: `ok`,
    `said`, and `status`, the answer's HTTP status. No code: it sends none of your data, so an address not saved yet is
    tried as without the switch, and a saved one only as it was saved, with the code."""
    if (body.url is None) == (body.target_id is None):
        raise ApiError(422, "invalid", "Say which address to send the test to: a new one, or a saved target")
    if not TESTS.hit(session["id_hash"]):
        raise ApiError(429, "too_many_tests", "That's a lot of tests in a minute. Wait a minute, then try again")
    row = None
    if body.url is None:
        row, stored = _get(conn, body.target_id), _stored(request)
        try:
            url, secret = (stored.open(_label(row["id"], w), row[f"{w}_enc"]) for w in ("url", "secret"))
        except secrets.SecretError:
            raise ApiError(409, "unreadable", f"loam can't read {row['host']}'s address with its key now. Save the address again") from None
        saved, own_network = row["name"], bool(row["own_network"])
    else:
        url, secret, saved, own_network = body.url, new_secret(), None, False
    host = _host(url, own_network)
    event = body.event or (row and row["event"])
    if event is None:
        raise ApiError(422, "invalid", "Choose an event for it first")
    kept = _fields(event, body.fields) if body.fields is not None else json.loads(row["fields_json"]) if row and row["event"] == event else TICKED[event]
    name = body.name or saved or host
    env = request.app.state.integrations
    shaped = framed(event, now_iso(), SAMPLES[event], kept, test=True).encode()
    answer = asyncio.run(attempt(url, own_network, secret, new_ulid(), shaped, name, transport=env.web_transport,
                                 resolve=env.web_resolve or reading_images.system_resolve))
    return {"ok": answer.ok, "said": answer.said + " Try again later." * (answer.again and answer.status is not None), "status": answer.status}
