"""The channel gateway's core (ADR 0009): agents reach email, Mattermost and other channels through loam,
without ever holding a credential, under one policy that every connector inherits.

**Connectors, accounts, grants.** A connector is a channel kind on the integration contract (core.Channel: discover
finds the account's resources, pull syncs its messages, send sends one). An account is an integration of a connector
plus its `account` row: a type that sets the ceiling (`yours`: read, nothing is ever sent from it; `agent`: send,
and it belongs to exactly one agent; `shared`: you choose), a level (loam.levels, ADR 0066: `restricted` for a new one,
whatever its type; any change of it takes a fresh code), credentials by SecretStore reference only. Grants are part of
an agent (loam.agents): what one allows is the lower of the grant and the ceiling (agents.grant_level). Adapters
translate; they never decide.

**The send policy** is `decide`, plain code with no model calls, in this order:
1. stopped or paused: all outgoing agent messages stopped (the global switch), the agent paused (its token is
   refused before this already) or the account switched off → refused;
2. a grant: no draft or send grant on the account → refused;
3. level: an agent acting above `standard` (agents.level_of, acting: what its definition reaches, what its run was
   handed, what another agent passed it; for a held draft, at least the level it was written at, `outbox.level`) sends
   only to you, your own addresses on that channel, on every connector → `403 level` otherwise (ADR 0066);
4. approval: a recipient not on the agent's allowlist for the channel, or a draft grant, holds the message for you;
5. limits: more than the agent's sends per hour on the channel, or longer than MAX_SIZE, holds it too (no attachments:
   `send` takes none);
6. otherwise it goes out. Every send, refusal, hold, approval and discard is in the audit log (gateway_log) with a
   content hash; the text is kept only in a held draft (outbox).

Held drafts wait in Approvals (Settings) with recipients, channel, full text and why; Send sends exactly that (drafts
never change) after the rules no approval can lift (1–3) are checked again, Discard drops it, even while it's being sent.
So while you have everything stopped nothing leaves: agents' sends are refused, not queued, and held drafts stay held
until you turn it back on (Discard still works). Agents' GitHub actions (loam.github_act, ADR 0063) wait in the same
list, as outbox rows with an `action_json`, under the same stop and in the same audit. Only your browser session manages accounts, allowlists, approvals and the stop
(/ui/api; the bearer gate answers 403 owner_only to tokens).

What comes in (reading messages, provenance labels, messages that wake an agent) is loam.inbound.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, ValidationError

from loam import agents, auth, db, levels, private_rules, secrets_api
from loam.errors import Invalid, NotFound
from loam.http import LOG_PAGE, ApiError, get_db, get_principal
from loam.integrations import api as integrations_api, core, engine, mail_auth, store
from loam.secrets import SecretError, audit_destination, log_changes, scrub

TYPES = ("yours", "agent", "shared")
CEILINGS = {"yours": "read", "agent": "send"}  # a shared account's is yours to choose
MAX_SIZE = 20_000  # characters of subject and body; a longer message waits for you
HOUR = timedelta(hours=1)
LOG_KEEP = timedelta(days=365)  # the audit log
DECIDED_KEEP = timedelta(days=30)  # a sent or discarded draft's text, as messages are kept
MESSAGES_KEEP = timedelta(days=30)  # inbound messages (loam.inbound), from when loam stored them


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def address(text: str) -> str:
    """A recipient as the gateway compares it: trimmed, any case.

    staff-engineer: one rule for every channel so far (email addresses, Mattermost's ids, which are lowercase); a
    connector whose ids are case-sensitive would need its own, declared on core.Channel. A connector may check the
    form an address takes on its channel (`check_address`: Mattermost's are ids), when one is added."""
    return text.strip().casefold()


def content_hash(message: core.Message) -> str:
    """Of what goes out: the HTML too when there is one (a message without keeps the hash it always had)."""
    fields = [list(message.to), message.subject, message.body, message.in_reply_to] + ([message.html] if message.html else [])
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


# --- the policy: plain code, no model calls ----------------------------------------------------------------------


@dataclass(frozen=True)
class Facts:
    """Everything the policy looks at, gathered before it decides."""

    agent: str  # its name, for the reasons
    stopped: bool  # all outgoing agent messages are stopped (the global switch)
    paused: bool
    enabled: bool  # the account isn't switched off
    account: str
    level: str | None  # what the agent's grant allows on the account (agents.grant_level); None: no grant
    acting: int  # the agent's level acting, a rank (agents.level_of; for a held draft, at least the draft's)
    why: str  # what put it there, in words
    recipients: tuple[str, ...]
    you: frozenset[str]  # your own addresses on the account's channel
    allowed: frozenset[str]  # the agent's allowlist on that channel
    sent_last_hour: int  # by the agent on that channel
    per_hour: int
    size: int  # characters of subject and body
    above: str | None = None  # the account's level when it's above the agent's clearance (ADR 0066): its grant is dormant


@dataclass(frozen=True)
class Decision:
    action: Literal["send", "hold", "refuse"]
    code: str | None = None  # a refusal's error code
    reason: str = ""


def decide(f: Facts) -> Decision:
    """In order. Steps 1–3 refuse; 4 and 5 hold the message for your approval, with every reason that applies."""
    if f.stopped:
        return Decision("refuse", "gateway_stopped", "All outgoing agent messages are stopped (Settings → Approval rules)")
    if f.paused:
        return Decision("refuse", "agent_paused", f"{f.agent} is paused")
    if not f.enabled:
        return Decision("refuse", "channel_disabled", f"{f.account} is switched off")
    if f.level not in ("draft", "send"):
        return Decision("refuse", "no_grant", f"{f.agent} has no grant to draft or send on {f.account}")
    if f.above:
        return Decision("refuse", "clearance", f"{f.account} is {f.above}, above {f.agent}'s clearance: its grant on it reads and sends"
                                               " nothing until its clearance is raised")
    others = [r for r in f.recipients if r not in f.you]
    if f.acting and others:
        yours = "" if f.you else " (none of your addresses on this channel are set: Settings → Addresses)"
        return Decision("refuse", "level", f"{f.agent} read {f.why}, so it can only send to you{yours};"
                                           f" not to {', '.join(others)}")
    held = []
    if f.level == "draft":
        held.append(f"{f.agent} may only draft on {f.account}")
    if strangers := [r for r in others if r not in f.allowed]:
        held.append(f"not on {f.agent}'s allowlist: {', '.join(strangers)}")
    if f.sent_last_hour >= f.per_hour:
        held.append(f"{f.agent} sent {f.sent_last_hour} on this channel in the last hour, its limit is {f.per_hour}")
    if f.size > MAX_SIZE:
        held.append(f"longer than {MAX_SIZE:,} characters")
    return Decision("hold", reason="; ".join(held)) if held else Decision("send")


# --- accounts ------------------------------------------------------------------------------------------------------


def channels() -> dict[str, type]:
    """The connectors: integration kinds that are channels."""
    return {name: kind for name, kind in core.KINDS.items() if core.is_channel(kind)}


def _connector(acct: sqlite3.Row) -> type:
    kind = core.KINDS.get(acct["kind"])
    if kind is None or not core.is_channel(kind):
        raise ApiError(503, "connector_missing", f"{acct['name']}'s connector ({acct['kind']}) isn't loaded")
    return kind


def get_account(conn: sqlite3.Connection, account_id: int) -> sqlite3.Row:
    acct = agents.account(conn, account_id)
    if acct is None:
        raise NotFound("No such account")
    return acct


def _holders(conn: sqlite3.Connection, account_id: int) -> list[tuple[sqlite3.Row, dict]]:
    """(agent, grant) for every live agent with a grant on the account."""
    return [(a, g) for a in agents.list_agents(conn) for g in agents.grants(a) if g["account_id"] == account_id]


def account_json(conn: sqlite3.Connection, acct: sqlite3.Row) -> dict:
    integration = store.get_integration(conn, acct["integration_id"])
    kind = core.KINDS.get(acct["kind"])
    names = agents.names(conn)
    resources = store.list_sources(conn, acct["integration_id"])
    return {
        "id": acct["integration_id"], "connector": acct["kind"], "channel": getattr(kind, "channel", None), "name": acct["name"],
        "type": acct["type"], "level": acct["level"], "ceiling": acct["ceiling"],
        "agent_id": acct["agent_id"], "agent": names[acct["agent_id"]] if acct["agent_id"] is not None else None,
        "read_only_by": {"provider": "provider and loam", "loam": "loam only"}.get(getattr(kind, "read_only_by", ""), None),
        "enabled": bool(integration["enabled"]), "health": integration["health"], "last_error": integration["last_error"],
        "secret_refs": store._loads(integration["secret_refs_json"], {}), "config": store._loads(integration["config_json"], {}),
        "resources": [{"id": r["id"], "remote_id": r["remote_id"], "name": r["name"], "synced": bool(r["visible"])} for r in resources],
        "grants": [{"agent_id": a["id"], "agent": a["name"], "level": g["level"], "effective": agents.grant_level(acct, a["id"], g["level"]),
                    "resources": g.get("resources")} for a, g in _holders(conn, acct["integration_id"])],
        "created_at": integration["created_at"], "modified_at": integration["modified_at"],
    }


def _policy(conn: sqlite3.Connection, given: dict, before: sqlite3.Row | None = None) -> dict:
    """An account's type, level, owner and ceiling, as stored: the type sets the ceiling (yours read, agent send). A
    type that changes takes its defaults again, but for the level, which only a change of its own moves (`levelled`):
    a new account's is `levels.DEFAULT`, whatever its type."""
    kept = dict(before) if before is not None and given.get("type", before["type"]) == before["type"] else {}
    out = {k: given.get(k, kept.get(k)) for k in ("type", "agent_id", "ceiling")}
    kind = out["type"]
    out["level"] = given.get("level") or (before["level"] if before is not None else levels.DEFAULT)
    if kind in CEILINGS:
        if given.get("ceiling") not in (None, CEILINGS[kind]):
            raise Invalid("Nothing is ever sent from your own accounts: their ceiling is read" if kind == "yours"
                          else "An agent's own account can send: its ceiling is send")
        out["ceiling"] = CEILINGS[kind]
    out["ceiling"] = out["ceiling"] or "read"
    if kind == "agent":
        if out["agent_id"] is None:
            raise Invalid("Pick the agent this account belongs to")
        agents.get(conn, out["agent_id"])  # a live agent
    elif given.get("agent_id") is not None:
        raise Invalid("Only an agent's own account belongs to an agent")
    else:
        out["agent_id"] = None
    return out


def _check_holders(conn: sqlite3.Connection, account_id: int, name: str, policy: dict) -> None:
    """A change to an account may not leave a grant on it that it no longer allows: no grant is ever above a ceiling
    or on another agent's account, so an agent's own edits never trip over one."""
    for agent, g in _holders(conn, account_id):
        if agents.grant_level(policy, agent["id"], g["level"]) != g["level"]:
            raise ApiError(409, "granted", f"{agent['name']} has a {g['level']} grant on {name} that this would exceed;"
                                           f" change {agent['name']}'s grant first")


def check_connector(name: str) -> None:
    if name not in channels():
        raise Invalid(f"No connector {name!r}" + (f"; available: {', '.join(sorted(channels()))}" if channels() else ": none is installed yet"))


def create_account(conn: sqlite3.Connection, body: dict) -> sqlite3.Row:
    check_connector(body["connector"])
    with db.write(conn):
        policy = _policy(conn, body)
        row = store.create_integration(conn, kind=body["connector"], name=body["name"], permission="read", default_tags=[],
                                       config=body["config"], secret_refs=body["secret_refs"],
                                       interval_s=getattr(channels()[body["connector"]], "interval_s", store.DEFAULT_INTERVAL))
        conn.execute("INSERT INTO account (integration_id, type, level, agent_id, ceiling) VALUES (?, ?, ?, ?, ?)",
                     (row["id"], policy["type"], policy["level"], policy["agent_id"], policy["ceiling"]))
    return get_account(conn, row["id"])


def update_account(conn: sqlite3.Connection, account_id: int, changes: dict) -> sqlite3.Row:
    """The policy (type, level, owner, ceiling) and the connection (name, credentials, config, enabled)."""
    connection = {k: changes.pop(k) for k in ("name", "secret_refs", "config", "enabled") if k in changes}
    with db.write(conn):
        acct = get_account(conn, account_id)
        if changes:
            policy = _policy(conn, changes, acct)
            _check_holders(conn, account_id, acct["name"], policy)
            conn.execute("UPDATE account SET type = ?, level = ?, agent_id = ?, ceiling = ? WHERE integration_id = ?",
                         (policy["type"], policy["level"], policy["agent_id"], policy["ceiling"], account_id))
        if connection:
            store.update_integration(conn, account_id, connection)
    return get_account(conn, account_id)


# --- allowlists and your addresses ---------------------------------------------------------------------------------


def _addresses(conn: sqlite3.Connection, agent_id: int, channel: str) -> frozenset[str]:
    return frozenset(r[0] for r in conn.execute("SELECT address FROM recipient WHERE agent_id = ? AND channel = ?", (agent_id, channel)))


def your_addresses(conn: sqlite3.Connection, channel: str) -> list[str]:
    """Your own addresses on the channel, sorted: who a message to you goes to."""
    return sorted(_addresses(conn, agents.OWNER_ID, channel))


def to_you(conn: sqlite3.Connection, channel: str) -> list[str]:
    """Where what loam sends you itself goes (the daily briefing): your main address on the channel, or with none
    marked all of yours."""
    main = conn.execute("SELECT address FROM recipient WHERE agent_id = ? AND channel = ? AND main = 1", (agents.OWNER_ID, channel)).fetchone()
    return [main[0]] if main else your_addresses(conn, channel)


def recipient_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "agent_id": row["agent_id"], "channel": row["channel"], "address": row["address"], "main": bool(row["main"]),
            "created_at": row["created_at"]}


# Your main email address is where a password reset's link goes, so a session alone mustn't change which one
# it is, nor remove one of yours: a fresh 6-digit code (ADR 0061's amendment). Adding one is free.
YOURS_CODE = ("Your main email address is where a password reset goes, so changing your main address or removing one of"
              " yours needs the 6-digit code your authenticator app shows now. Type it below, then press Main or Remove again.")


def _recipient(conn: sqlite3.Connection, recipient_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM recipient WHERE id = ?", (recipient_id,)).fetchone()
    if row is None:
        raise NotFound("No such recipient")
    return row


def _yours(conn: sqlite3.Connection, recipient_id: int) -> sqlite3.Row:
    row = _recipient(conn, recipient_id)
    if row["agent_id"] != agents.OWNER_ID:
        raise Invalid("Only one of your own addresses can be your main one")
    return row


def set_main(conn: sqlite3.Connection, recipient_id: int, main: bool, claim: Callable[[sqlite3.Row], None] = lambda row: None) -> sqlite3.Row:
    """One of your own addresses as your main one on its channel, the one before no longer; or, `main` false, none.
    `claim`: called with the row in the write, before it changes (the route's fresh code, `patch_recipient`); the CLI
    (`loam main-address`) has none, as whoever runs it is on the computer loam runs on."""
    with db.write(conn):
        row = _yours(conn, recipient_id)
        claim(row)
        if main:
            conn.execute("UPDATE recipient SET main = 0 WHERE agent_id = ? AND channel = ? AND main = 1", (agents.OWNER_ID, row["channel"]))
        conn.execute("UPDATE recipient SET main = ? WHERE id = ?", (int(main), recipient_id))
    return conn.execute("SELECT * FROM recipient WHERE id = ?", (recipient_id,)).fetchone()


def _check_yours(env: engine.Env | None, conn: sqlite3.Connection, name: str, kind: type, value: str, adding: int | None = None) -> None:
    """One of your own addresses on a channel whose ids don't say what they are (Mattermost: a user's or a channel's):
    the connector's switched-on accounts, and `adding` (an account being set up, not on yet), are asked (`check_yours`)
    whether it's a person who may be you, so a channel never becomes "you" (a restricted agent may send to you), nor a
    bot, nor an agent's own user (its own posts would be yours, and wake it). Every account that isn't yours is asked,
    since only it knows its own user: the assistant's id is a person to Ben's account. So one of them that can't answer
    (its server down, its token gone) refuses the address: its silence isn't a no. A `yours` account is asked only when
    none of those answered, and the first that answers decides the rest."""
    rows = conn.execute("SELECT i.*, a.type AS account_type FROM integration i JOIN account a ON a.integration_id = i.id"
                        " WHERE i.kind = ? AND (i.enabled = 1 OR i.id = ?) ORDER BY a.type = 'yours', i.id", (name, adding)).fetchall()
    if env is None or not rows:
        raise Invalid(f"Switch on a {kind.channel} account first: loam asks it whether {value} is a person")
    answered = False
    for row in rows:
        theirs = row["account_type"] != "yours"
        if answered and not theirs:
            break  # a person, by an account that isn't yours, and none of theirs is its own user
        try:
            why = kind().check_yours(engine.make_ctx(env, row, []), value, theirs)
        except (core.IntegrationError, SecretError):
            if theirs:  # only it can say whether this is its own user
                raise Invalid(f"{row['name']} didn't answer whether {value} is its own user: Test it on Settings → Channels, or switch it off") from None
            continue  # another of yours may answer
        if why:
            raise Invalid(why)
        answered = True
    if not answered:
        raise Invalid(f"No {kind.channel} account answered whether {value} is a person: Test them on Settings → Channels")


def add_recipient(conn: sqlite3.Connection, agent_id: int, channel: str, text: str, env: engine.Env | None = None,
                  adding: int | None = None) -> sqlite3.Row:
    """On the agent's allowlist for the channel, or with agent_id 0 one of your own addresses. Adding it again is harmless.
    `env`: to ask a connector that checks your own addresses at the provider (`check_yours`: Mattermost); `adding`, an
    account being set up and not on yet, is asked too (loam.cli.mattermost_add)."""
    found = next(((n, k) for n, k in channels().items() if k.channel == channel), None)
    if found is None:
        raise Invalid(f"No channel {channel!r}")
    name, kind = found
    if agent_id != agents.OWNER_ID:
        agents.get(conn, agent_id)
    value = address(text)
    if not value or any(c.isspace() for c in value):
        raise Invalid("An address is one word, e.g. ana@example.org or @ana")
    if callable(getattr(kind, "check_address", None)) and (why := kind.check_address(value)):  # a channel's own form (Mattermost: ids)
        raise Invalid(why)
    if agent_id == agents.OWNER_ID and callable(getattr(kind, "check_yours", None)):
        _check_yours(env, conn, name, kind, value, adding)
    with db.write(conn):
        conn.execute("INSERT OR IGNORE INTO recipient (agent_id, channel, address, created_at) VALUES (?, ?, ?, ?)",
                     (agent_id, channel, value, _iso(_now())))
    return conn.execute("SELECT * FROM recipient WHERE agent_id = ? AND channel = ? AND address = ?", (agent_id, channel, value)).fetchone()


# --- the global stop --------------------------------------------------------------------------------------


def stop_history(conn: sqlite3.Connection, limit: int = 1) -> list[sqlite3.Row]:
    """The switch's flips, newest first: the first is its state now (none: it was never on)."""
    return conn.execute("SELECT * FROM gateway_stop ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def stopped(conn: sqlite3.Connection) -> bool:
    return bool((stop_history(conn) or [{"stopped": 0}])[0]["stopped"])


def set_stopped(conn: sqlite3.Connection, on: bool, by: int) -> None:
    """Turn every agent's outgoing messages off or on again, logged with when and by whom. Setting it to what it is
    already adds nothing, so a double click is one flip.

    staff-engineer: a message already past the policy when you flip it (decided, now with the connector) still goes
    out; every decision after the flip's write sees it, as both take the write lock."""
    with db.write(conn):
        if stopped(conn) != on:
            conn.execute("INSERT INTO gateway_stop (at, stopped, by_id) VALUES (?, ?, ?)", (_iso(_now()), int(on), by))


# --- sending -------------------------------------------------------------------------------------------------------


def _log(conn: sqlite3.Connection, agent_id: int, acct: sqlite3.Row, channel: str, action: str, message: core.Message, *,
         reason: str | None = None, outbox_id: int | None = None, by: int | None = None, run_id: int | None = None) -> int:
    return conn.execute(
        "INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, reason, outbox_id, by_id, run_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (_iso(_now()), agent_id, acct["integration_id"], channel, action, json.dumps(list(message.to)), content_hash(message), reason,
         outbox_id, agent_id if by is None else by, run_id)).lastrowid


def _facts(conn: sqlite3.Connection, agent: sqlite3.Row, acct: sqlite3.Row, channel: str, message: core.Message, acting: bool = False,
           held: sqlite3.Row | None = None) -> Facts:
    """`acting`: the agent sends now, so its run's level counts (agents.level_of); when you approve, its level now and the
    level the draft was written at (`held`, outbox.level), whichever is higher."""
    level, why = agents.level_of(conn, agent["id"], acting=acting)
    if held is not None and held["level"] > level:
        level, why = held["level"], "data earlier in the run that wrote it"
    grant = next((g for g in agents.grants(agent) if g["account_id"] == acct["integration_id"]), None)
    since = _iso(_now() - HOUR)
    sent = conn.execute("SELECT count(*) FROM gateway_log WHERE agent_id = ? AND channel = ? AND action = 'sent' AND at > ?",
                        (agent["id"], channel, since)).fetchone()[0]
    return Facts(agent=agent["name"], stopped=stopped(conn), paused=agent["state"] == "paused", enabled=bool(acct["enabled"]),
                 account=acct["name"],
                 level=grant and agents.grant_level(acct, agent["id"], grant["level"]),
                 acting=level, why=why, recipients=message.to,
                 you=_addresses(conn, agents.OWNER_ID, channel), allowed=_addresses(conn, agent["id"], channel),
                 sent_last_hour=sent, per_hour=agent["max_sends_per_hour"], size=len(message.subject or "") + len(message.body),
                 above=acct["level"] if levels.above(acct["level"], agents.cleared(conn, agent)) else None)  # a run's: under its ceiling


def _deliver(env: engine.Env, conn: sqlite3.Connection, acct: sqlite3.Row, kind: type, message: core.Message) -> core.Sent:
    """The one place an adapter's send is called: after the policy, with the account's own secrets. A connector's
    error comes back as 502 with a message scrubbed of every secret value."""
    try:
        return kind().send(engine.make_ctx(env, store.get_integration(conn, acct["integration_id"]), []), message)
    except (core.IntegrationError, SecretError) as exc:
        raise ApiError(502, "remote", scrub(str(exc)) or "the channel refused it") from None


@dataclass(frozen=True)
class Outcome:
    """What became of a message, and its row in the audit (`log_id`): sent (`remote_key`), held (`outbox_id`), or refused
    or failed at the connector, with the status, code and reason an error answer carries."""

    action: Literal["sent", "held", "refused", "failed"]
    log_id: int | None  # None only for a caller's own failure before the gateway (loam.briefing)
    status: int
    code: str | None = None
    reason: str | None = None
    outbox_id: int | None = None
    remote_key: str | None = None


def attempt(env: engine.Env, conn: sqlite3.Connection, agent_id: int, account_id: int, message: core.Message,
            run_id: int | None = None) -> Outcome:
    """An agent's message: decided, then sent, held or refused, and logged whichever it is, with the run it came from
    (`run_id`, when it used a run token). The decision and its log row land in one write, so two sends at once
    can't both slip under the hourly limit; a send that then fails at the connector is logged as failed instead. Every
    outcome is returned, not raised (`send` raises): only a missing account or connector raises, before anything is logged."""
    message = core.Message(tuple(dict.fromkeys(address(t) for t in message.to)), message.body, message.subject, message.in_reply_to,
                           message.html)
    with db.write(conn):
        agent, acct = agents.get(conn, agent_id), agents.account(conn, account_id)
        if acct is None:
            raise NotFound("No such account")
        kind = _connector(acct)
        decision = decide(_facts(conn, agent, acct, kind.channel, message, acting=True))
        if decision.action == "refuse":
            entry = _log(conn, agent_id, acct, kind.channel, "refused", message, reason=f"{decision.code}: {decision.reason}", run_id=run_id)
        elif decision.action == "hold":
            draft = conn.execute(
                "INSERT INTO outbox (agent_id, account_id, recipients_json, subject, body, in_reply_to, html, content_hash, reason, created_at,"
                " level) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (agent_id, account_id, json.dumps(list(message.to)), message.subject, message.body, message.in_reply_to, message.html,
                 content_hash(message), decision.reason, _iso(_now()), agents.marked(conn, agent_id))).lastrowid
            entry = _log(conn, agent_id, acct, kind.channel, "held", message, reason=decision.reason, outbox_id=draft, run_id=run_id)
        else:
            entry = _log(conn, agent_id, acct, kind.channel, "sent", message, run_id=run_id)
    if decision.action == "refuse":  # after the write: the refusal stays in the log
        return Outcome("refused", entry, 403, decision.code or "refused", decision.reason)
    if decision.action == "hold":
        return Outcome("held", entry, 202, reason=decision.reason, outbox_id=draft)
    try:
        sent = _deliver(env, conn, acct, kind, message)
    except ApiError as exc:
        with db.write(conn):
            conn.execute("UPDATE gateway_log SET action = 'failed', reason = ? WHERE id = ?", (exc.message, entry))
        return Outcome("failed", entry, exc.status, exc.code, exc.message)
    return Outcome("sent", entry, 200, remote_key=sent.remote_key)


def send(env: engine.Env, conn: sqlite3.Connection, agent_id: int, account_id: int, message: core.Message,
         run_id: int | None = None) -> tuple[int, dict]:
    """`attempt`, answered as /send does: (status code, answer), a refusal or a failure raised with its reason."""
    out = attempt(env, conn, agent_id, account_id, message, run_id)
    if out.action in ("refused", "failed"):
        raise ApiError(out.status, out.code or out.action, out.reason or "")
    if out.action == "held":
        return 202, {"status": "held", "id": out.outbox_id, "reason": out.reason}
    return 200, {"status": "sent", "remote_key": out.remote_key}


# --- the approval queue --------------------------------------------------------------------------------------------


def draft_json(row: sqlite3.Row, names: dict[int, str], acct: sqlite3.Row | None) -> dict:
    """A held message, or a held GitHub action (`github`: what loam.github_act.draft_json says of it; null for a message)."""
    kind = core.KINDS.get(acct["kind"]) if acct is not None else None
    return {"id": row["id"], "agent_id": row["agent_id"], "agent": names[row["agent_id"]], "account_id": row["account_id"],
            "account": acct["name"] if acct is not None else None, "channel": getattr(kind, "channel", None),
            "to": json.loads(row["recipients_json"]), "subject": row["subject"], "body": row["body"], "in_reply_to": row["in_reply_to"],
            "has_html": row["html"] is not None, "content_hash": row["content_hash"], "reason": row["reason"], "status": row["status"],
            "error": row["error"], "github": None,
            "created_at": row["created_at"], "decided_at": row["decided_at"]}


def waiting(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM outbox WHERE status IN ('held', 'sending') ORDER BY created_at, id").fetchall()


def _draft(conn: sqlite3.Connection, draft_id: int, sending: bool = False) -> sqlite3.Row:
    """A held draft, or with `sending` one being sent too (Discard); 409 once it's decided."""
    row = conn.execute("SELECT * FROM outbox WHERE id = ?", (draft_id,)).fetchone()
    if row is None:
        raise NotFound("No such draft")
    if row["status"] != "held" and not (sending and row["status"] == "sending"):
        raise ApiError(409, "decided", {"sending": "It's being sent", "sent": "It was sent", "discarded": "It was discarded"}[row["status"]])
    return row


def _message(row: sqlite3.Row) -> core.Message:
    return core.Message(tuple(json.loads(row["recipients_json"])), row["body"], row["subject"], row["in_reply_to"], row["html"])


def approve(env: engine.Env, conn: sqlite3.Connection, draft_id: int, request: Request, code: str = "", always: bool = False,
            session: str | None = None) -> sqlite3.Row:
    """Send: the draft exactly as stored, which is what you were shown. What approval lifts is the allowlist, a draft
    grant and the limits; the rules before them (stopped, paused, switched off, no grant, taint) are checked again as
    things are now, and refuse it (409): while everything is stopped, it stays held. Claimed as `sending` first, so a
    second click can't send it twice; a failure at the connector puts it back, with the error. Discarded while it was
    being sent, it stays discarded whatever the connector answers (each update after the send is only of a `sending`
    row), and the log says what became of it. A held GitHub write is loam.github_act's to post, once or `always` (with
    `code`, the fresh 6-digit one Allow always needs, `request` for its lockouts, `session` for its audit); a message
    takes neither.

    staff-engineer: a crash while the connector sends leaves it `sending`: check the channel, then Discard it. A draft with
    `html` (the daily briefing's, which loam rendered from the same content as its text) sends that too; Approvals says so,
    and shows the text."""
    held = conn.execute("SELECT * FROM outbox WHERE id = ?", (draft_id,)).fetchone()
    if held is not None and held["action_json"] is not None:
        from loam import github_act  # loam.github_act imports this module

        github_act.approve(env, conn, _draft(conn, draft_id), request, code, always, session)
        return conn.execute("SELECT * FROM outbox WHERE id = ?", (draft_id,)).fetchone()
    if always:
        raise ApiError(422, "invalid", "Allow always is for GitHub writes: a message is sent once")
    with db.write(conn):
        row = _draft(conn, draft_id)
        agent = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (row["agent_id"],)).fetchone()
        if agent is None:
            raise ApiError(409, "agent_deleted", "Its agent was deleted: discard it")
        acct = get_account(conn, row["account_id"])
        kind, message = _connector(acct), _message(row)
        decision = decide(_facts(conn, agent, acct, kind.channel, message, held=row))
        if decision.action == "refuse":
            raise ApiError(409, decision.code or "refused", decision.reason)
        conn.execute("UPDATE outbox SET status = 'sending' WHERE id = ?", (draft_id,))
    try:
        _deliver(env, conn, acct, kind, message)
    except ApiError as exc:
        with db.write(conn):
            conn.execute("UPDATE outbox SET status = 'held', error = ? WHERE id = ? AND status = 'sending'", (exc.message, draft_id))
            _log(conn, row["agent_id"], acct, kind.channel, "failed", message, reason=exc.message, outbox_id=draft_id, by=agents.OWNER_ID)
        raise
    with db.write(conn):
        conn.execute("UPDATE outbox SET status = 'sent', error = NULL, decided_at = ? WHERE id = ? AND status = 'sending'", (_iso(_now()), draft_id))
        _log(conn, row["agent_id"], acct, kind.channel, "approved", message, outbox_id=draft_id, by=agents.OWNER_ID)
    return conn.execute("SELECT * FROM outbox WHERE id = ?", (draft_id,)).fetchone()


def discard(conn: sqlite3.Connection, draft_id: int) -> sqlite3.Row:
    """Held or being sent (a crash while sending leaves it so: Approvals asks you to look first): it's discarded, and a
    send that finishes after this leaves it so (approve), its log saying it went."""
    with db.write(conn):
        row = _draft(conn, draft_id, sending=True)
        conn.execute("UPDATE outbox SET status = 'discarded', decided_at = ? WHERE id = ?", (_iso(_now()), draft_id))
        if row["action_json"] is not None:  # a GitHub action: its account is a github integration, not a channel's
            from loam import github_act  # loam.github_act imports this module

            github_act.log_held(conn, row, "discarded", reason="refused")
        else:
            acct = get_account(conn, row["account_id"])  # deleting an account deletes its drafts
            _log(conn, row["agent_id"], acct, getattr(core.KINDS.get(acct["kind"]), "channel", acct["kind"]), "discarded", _message(row),
                 outbox_id=draft_id, by=agents.OWNER_ID)
    return conn.execute("SELECT * FROM outbox WHERE id = ?", (draft_id,)).fetchone()


# The messages a contact's history links: their item ids. Kept past their 30 days (purge, loam.inbound.keep_envelope).
LINKED_MESSAGES = ("SELECT json_extract(e.source, '$.id') FROM contact_entry e WHERE json_extract(e.source, '$.kind') = 'message'"
                   " AND json_extract(e.source, '$.id') IS NOT NULL")  # a NULL in NOT IN would keep every message


def purge(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    """The gateway's retention, with the daily purge: the audit log after a year; a sent or discarded
    draft's text, and an inbound message, 30 days after loam stored it (they stay at the provider; a sender's own
    dates count for nothing here). Held drafts wait for you. A message a contact's history links stays, and so does the
    copy loam keeps of it (inbound.keep_envelope); once no entry links it, both go when its 30 days are over.
    A message in a folder a #private rule names stays while a copy of it (its Message-ID) in another of its account's
    folders does, as it's what marks that copy (loam.private_rules); it goes with the last of them."""
    now = now or _now()
    linked = LINKED_MESSAGES
    old = f"DELETE FROM item WHERE item_type = 'message' AND fetched_at < ? AND id NOT IN ({linked})"
    with db.write(conn):
        conn.execute("DELETE FROM gateway_log WHERE at < ?", (_iso(now - LOG_KEEP),))
        conn.execute("DELETE FROM outbox WHERE status IN ('sent', 'discarded') AND decided_at < ?", (_iso(now - DECIDED_KEEP),))
        conn.execute(f"{old} AND source_id NOT IN ({private_rules.RULED_SOURCES})", (_iso(now - MESSAGES_KEEP),))  # first: what a ruled copy waits for
        conn.execute(f"{old} AND NOT {private_rules.UNRULED_COPY}", (_iso(now - MESSAGES_KEEP),))
        conn.execute(f"DELETE FROM kept_message WHERE stored_at < ? AND item_id NOT IN ({linked})", (_iso(now - MESSAGES_KEEP),))


def log_json(row: sqlite3.Row, names: dict[int, str]) -> dict:
    """A row of the audit; a GitHub action's with its repository's GitHub id, its kind and, once posted, its URL (null
    for a message), and `asked_github`: a refusal decided after loam asked GitHub, which counts toward the account's hour
    (false for everything else)."""
    return {"id": row["id"], "at": row["at"], "agent_id": row["agent_id"], "agent": names[row["agent_id"]], "account_id": row["account_id"],
            "channel": row["channel"], "action": row["action"], "to": json.loads(row["recipients_json"]), "content_hash": row["content_hash"],
            "reason": row["reason"], "outbox_id": row["outbox_id"], "by": names[row["by_id"]], "run_id": row["run_id"],
            "repo_id": row["repo_id"], "kind": row["kind"], "result": row["result"], "asked_github": bool(row["asked_github"])}


# --- HTTP: owner routes (/ui/api) ----------------------------------------------------------------------------------

Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
owner_router = APIRouter()


def _env(request: Request) -> engine.Env:
    return request.app.state.integrations


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccountCreate(_Body):
    connector: str
    name: Text
    type: Literal[TYPES]
    level: levels.Level | None = None  # any but `levels.DEFAULT` takes a fresh code (ADR 0066)
    agent_id: int | None = None  # type agent: whose
    ceiling: Literal[agents.LEVELS] | None = None  # shared only; the type sets the others
    secret_refs: dict[str, str] = {}
    config: dict = {}
    code: auth.Code = ""  # a fresh 6-digit code, when it names a secret (ADR 0061) or starts at another level (ADR 0066)


class AccountPatch(_Body):
    name: Text | None = None
    type: Literal[TYPES] | None = None
    level: levels.Level | None = None  # any change of it takes a fresh code (ADR 0066)
    agent_id: int | None = None
    ceiling: Literal[agents.LEVELS] | None = None
    secret_refs: dict[str, str] | None = None
    config: dict | None = None
    enabled: bool | None = None
    code: auth.Code = ""  # a fresh 6-digit code, when it changes where the account sends its secrets (ADR 0061) or its level (ADR 0066)


class RecipientIn(_Body):
    agent_id: int  # 0: one of your own addresses
    channel: Annotated[str, StringConstraints(min_length=1, max_length=40)]
    address: Annotated[str, StringConstraints(min_length=1, max_length=320)]


class RecipientPatch(_Body):
    main: bool  # your main address on its channel (yours only)
    code: auth.Code = ""  # the fresh code a change of which one is main takes


class RecipientRemove(_Body):
    code: auth.Code = ""  # the fresh code removing one of your own addresses takes


@owner_router.get("/accounts")
def get_accounts(conn: Conn) -> dict:
    """Every account, and the connectors one can be added with."""
    rows = conn.execute("SELECT integration_id FROM account ORDER BY integration_id").fetchall()
    return {"accounts": [account_json(conn, get_account(conn, r[0])) for r in rows],
            "connectors": [{"connector": name, "channel": k.channel, "secret_fields": list(k.secret_fields),
                            "optional_secret_fields": list(getattr(k, "optional_secret_fields", ())),
                            "config_schema": k.Config.model_json_schema()} for name, k in sorted(channels().items())]}


@owner_router.post("/accounts", status_code=201)
def post_account(conn: Conn, request: Request, session: auth.Session, body: AccountCreate) -> dict:
    check_connector(body.connector)  # before the code is asked for, as the body's other checks
    made = secrets_api.gated_create(conn, request, session, body.code, body.connector, body.config, body.secret_refs,
                                    lambda: store.get_integration(conn, create_account(conn, body.model_dump(exclude={"code"}))["integration_id"]),
                                    ["level"] if (body.level or levels.DEFAULT) != levels.DEFAULT else [])
    return account_json(conn, get_account(conn, made["id"]))


# Settings → Setup's "Your mail" (ADR 0062): one of your own mailboxes, for agents to read.
MAIL = "imap-smtp"
YOUR_MAIL = integrations_api.Connectable(
    name="Your mail", secrets=("imap_password",), labels={"imap_password": "The password"},
    refused="The username or password was refused. If your provider has app passwords, make one for loam and use it here.",
    not_found="loam reached that server, but couldn't open your mailbox there. Check the server's address, or try again later.",
    bad_config={"address": "Your email address: that isn't one. It looks like sam@example.org",
                "imap_host": "The address of your mail server looks like imap.example.org, with nothing in front of it",
                "imap_username": "The username: loam takes one without spaces, at most 320 characters"})


class MailConnect(_Body):
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)]
    server: Annotated[str, StringConstraints(strip_whitespace=True, max_length=260)]  # imap.example.org, or with :port
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] = ""  # empty: the address
    password: SecretStr  # saved in loam's store under a name loam picks, never in the config
    code: auth.Code = ""  # a fresh 6-digit code: always, as it saves a secret


@owner_router.post("/accounts/connect", status_code=201)
def connect_mail(conn: Conn, request: Request, session: auth.Session, body: MailConnect) -> dict:
    """Settings → Setup's "Your mail" (ADR 0062): one of your own mailboxes and its password, for one fresh
    code, the login tried first (secrets_api.gated_connect has the order). It's `yours`: its ceiling is read, nothing is
    ever sent from it, and it's `restricted`, as every new source is, so an agent you let read it can send only to you.
    Over IMAP with TLS from the start, port 993 unless the server's address says another; the username, the address as
    typed unless given, is config (a server may tell Sam@ from sam@: only the check and the account's name take it
    lowercased). Its folders found, the inbox synced, switched on, and its first sync starts."""
    check_connector(MAIL)
    kind = channels()[MAIL]
    address = body.address.lower()  # to check and to name it by; the login is as typed
    if not mail_auth.ADDRESS.match(address):
        raise Invalid(YOUR_MAIL.bad_config["address"])
    host, colon, port = body.server.partition(":")
    try:
        config = kind.Config.model_validate({"imap_host": host, "imap_port": port if colon else 993, "imap_tls": "tls",
                                             "imap_username": body.username or body.address}).model_dump()
    except ValidationError as exc:
        where = str((exc.errors()[0].get("loc") or ("",))[0])
        raise Invalid(YOUR_MAIL.bad_config.get(where, YOUR_MAIL.bad_config["imap_host"])) from None  # a port: the server's
    values = {"imap_password": body.password.get_secret_value()}

    def create(refs: dict[str, str], found: list) -> sqlite3.Row:
        made = create_account(conn, {"connector": MAIL, "name": address if len(address) <= 60 else YOUR_MAIL.name, "type": "yours",
                                     "config": config, "secret_refs": refs})
        store.upsert_sources(conn, made["integration_id"], found)
        return store.update_integration(conn, made["integration_id"], {"enabled": True})

    row = secrets_api.gated_connect(conn, request, session, body.code, MAIL, config, values, YOUR_MAIL.labels,
                                    lambda: integrations_api.tried(conn, request, kind, YOUR_MAIL, config, values), create)
    request.app.state.scheduler.spawn_from_thread(request.app.state.loop, row["id"], "manual")  # its first sync, now
    return account_json(conn, get_account(conn, row["id"]))


@owner_router.get("/accounts/{account_id}")
def get_one_account(conn: Conn, account_id: int) -> dict:
    return account_json(conn, get_account(conn, account_id))


@owner_router.patch("/accounts/{account_id}")
def patch_account(conn: Conn, request: Request, session: auth.Session, account_id: int, body: AccountPatch) -> dict:
    changes = body.model_dump(exclude_unset=True, exclude={"code"})
    for required in ("name", "type", "level", "ceiling", "secret_refs", "config", "enabled"):
        if required in changes and changes[required] is None:
            raise Invalid(f"{required} cannot be null")
    get_account(conn, account_id)

    def levelled() -> list[str]:  # its level, either way (ADR 0066): asked before the code and again in the write
        was = get_account(conn, account_id)["level"]
        return ["level"] if changes.get("level", was) != was else []

    secrets_api.gated_update(conn, request, session, body.code, account_id, changes, lambda: update_account(conn, account_id, changes), levelled)
    return account_json(conn, get_account(conn, account_id))


@owner_router.delete("/accounts/{account_id}", status_code=204)
def delete_account(conn: Conn, request: Request, session: auth.Session, account_id: int) -> Response:
    """For good, with its resources, messages and held drafts. Grants on it grant nothing from now on (its id never
    comes back) and leave the agents' definitions at their next save. The secret loam named for it when Settings → Setup
    connected it goes too, in the same write, audited (ADR 0062)."""
    get_account(conn, account_id)
    integration, ip = store.get_integration(conn, account_id), auth.client_ip(request)
    with db.write(conn):
        store.delete_integration(conn, account_id)
        forgotten = secrets_api.forget_connected(conn, integration, ip, session["id_hash"][:16])
    log_changes(forgotten, ip)
    return Response(status_code=204)


@owner_router.get("/recipients")
def get_recipients(conn: Conn, agent_id: int | None = None) -> dict:
    """Allowlists and your own addresses (agent_id 0); one agent's, or with none given everyone's."""
    where, args = ("WHERE agent_id = ?", (agent_id,)) if agent_id is not None else ("", ())
    rows = conn.execute(f"SELECT * FROM recipient {where} ORDER BY agent_id, channel, address", args).fetchall()
    return {"recipients": [recipient_json(r) for r in rows]}


def names(env: engine.Env, conn: sqlite3.Connection) -> dict[str, str]:
    """Who the addresses on your page are, where a channel's ids say nothing (Mattermost: user id → "@username"),
    asked of the channel's first switched-on account. Best effort: one that can't be asked names none."""
    out: dict[str, str] = {}
    for name, kind in channels().items():
        if not callable(getattr(kind, "names", None)):
            continue
        wanted = sorted({r[0] for r in conn.execute("SELECT address FROM recipient WHERE channel = ?", (kind.channel,))})
        first = conn.execute("SELECT i.* FROM integration i JOIN account a ON a.integration_id = i.id WHERE i.kind = ? AND i.enabled = 1"
                             " ORDER BY i.id LIMIT 1", (name,)).fetchone()
        if wanted and first is not None:
            try:
                out |= kind().names(engine.make_ctx(env, first, []), wanted)
            except (core.IntegrationError, SecretError):
                pass
    return out


@owner_router.get("/recipients/names")
def get_names(conn: Conn, request: Request) -> dict:
    """{address: name} for the addresses on allowlists and yours that their channel can name (Mattermost's user ids)."""
    return {"names": names(_env(request), conn)}


@owner_router.post("/recipients", status_code=201)
def post_recipient(conn: Conn, request: Request, body: RecipientIn) -> dict:
    return recipient_json(add_recipient(conn, body.agent_id, body.channel, body.address, _env(request)))


def _audit_yours(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, field: str) -> None:
    """In the change's write, as a #private rule's are (destination_log, under loam's own id): names, never an address."""
    audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, "changed", [field], auth.client_ip(request), session["id_hash"][:16])


@owner_router.patch("/recipients/{recipient_id}")
def patch_recipient(conn: Conn, request: Request, session: auth.Session, recipient_id: int, body: RecipientPatch) -> dict:
    """Which of your addresses is main: a fresh code when that changes, worked out again in the write from the
    row as it is then. The same answer again is free."""
    row = _yours(conn, recipient_id)
    step = auth.code_if_needed(conn, request, body.code, bool(row["main"]) != body.main, "A change of your main address", YOURS_CODE)

    def claim(now: sqlite3.Row) -> None:
        changes = bool(now["main"]) != body.main
        auth.claim_if_needed(conn, step, changes, YOURS_CODE)
        if changes:
            _audit_yours(conn, request, session, f"recipients.{recipient_id}.main")
    return recipient_json(set_main(conn, recipient_id, body.main, claim))


@owner_router.delete("/recipients/{recipient_id}", status_code=204)
def delete_recipient(conn: Conn, request: Request, session: auth.Session, recipient_id: int, body: RecipientRemove | None = None) -> Response:
    """An agent's allowlist entry: free. One of your own addresses: a fresh code (`{"code"}` in the body, never
    the URL), as a reset's link and the mail that says your password changed go to them."""
    yours = lambda row: row["agent_id"] == agents.OWNER_ID
    step = auth.code_if_needed(conn, request, body.code if body else "", yours(_recipient(conn, recipient_id)),
                               "Removing one of your addresses", YOURS_CODE)
    with db.write(conn):
        mine = yours(_recipient(conn, recipient_id))  # worked out again in the write, from the row read there
        auth.claim_if_needed(conn, step, mine, YOURS_CODE)
        conn.execute("DELETE FROM recipient WHERE id = ?", (recipient_id,))
        if mine:
            _audit_yours(conn, request, session, f"recipients.{recipient_id}.removed")
    return Response(status_code=204)


def _drafts_json(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict]:
    from loam import github_act  # loam.github_act imports this module

    names, out = agents.names(conn), []
    for r in rows:
        if r["action_json"] is None:
            out.append(draft_json(r, names, agents.account(conn, r["account_id"])))
        else:
            hub = conn.execute("SELECT name FROM integration WHERE id = ?", (r["account_id"],)).fetchone()
            out.append(draft_json(r, names, None) | {"account": hub and hub[0], "channel": "github", "github": github_act.draft_json(conn, r)})
    return out


@owner_router.get("/outbox")
def get_outbox(conn: Conn) -> dict:
    """Approvals, oldest first; `held` is the badge's count, `stopped` whether the global stop is on (the badge says so)."""
    rows = waiting(conn)
    return {"drafts": _drafts_json(conn, rows), "held": sum(1 for r in rows if r["status"] == "held"), "stopped": stopped(conn)}


class DraftSendIn(_Body):
    always: bool = False  # a held GitHub write: Allow always, not once
    code: auth.Code = ""  # a fresh 6-digit code: Allow always needs one (ADR 0061)


@owner_router.post("/outbox/{draft_id}/send")
def send_draft(conn: Conn, request: Request, session: auth.Session, draft_id: int, body: DraftSendIn | None = None) -> dict:
    """Send a held message, or allow a held GitHub write once (`always` false) or always (`always` true, with `code`)."""
    body = body or DraftSendIn()
    return _drafts_json(conn, [approve(_env(request), conn, draft_id, request, body.code, body.always, session["id_hash"][:16])])[0]


@owner_router.post("/outbox/{draft_id}/discard")
def discard_draft(conn: Conn, draft_id: int) -> dict:
    return _drafts_json(conn, [discard(conn, draft_id)])[0]


class StopIn(_Body):
    stopped: bool


def _stop_json(conn: sqlite3.Connection) -> dict:
    names = agents.names(conn)
    history = [{"id": r["id"], "at": r["at"], "stopped": bool(r["stopped"]), "by": names[r["by_id"]]} for r in stop_history(conn, 50)]
    return {"stopped": bool(history and history[0]["stopped"]), "history": history}


@owner_router.get("/gateway/stop")
def get_stop(conn: Conn) -> dict:
    """Whether all outgoing agent messages are stopped, and the switch's last 50 flips, newest first."""
    return _stop_json(conn)


@owner_router.patch("/gateway/stop")
def patch_stop(conn: Conn, body: StopIn) -> dict:
    """Stop all outgoing agent messages, or let them go again. Your session only: tokens get 403 owner_only."""
    set_stopped(conn, body.stopped, agents.OWNER_ID)
    return _stop_json(conn)


@owner_router.get("/gateway/log")
def get_log(conn: Conn, agent_id: int | None = None, limit: Annotated[int, Query(ge=1, le=500)] = LOG_PAGE,
            before: Annotated[int | None, Query(ge=1)] = None) -> dict:
    """The audit, newest first: every send, refusal, hold, approval and discard, with hashes, never text. `limit` rows,
    older than row `before` for the next page."""
    filters = [(f, v) for f, v in (("agent_id = ?", agent_id), ("id < ?", before)) if v is not None]
    where = " AND ".join(f for f, _ in filters) or "1"
    rows = conn.execute(f"SELECT * FROM gateway_log WHERE {where} ORDER BY id DESC LIMIT ?", (*(v for _, v in filters), limit)).fetchall()
    names = agents.names(conn)
    return {"log": [log_json(r, names) for r in rows]}


# --- HTTP: the agents' route (/api/v1) -----------------------------------------------------------------------------

api_router = APIRouter()
Principal = Annotated[int, Depends(get_principal)]
Address = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=320)]


class SendIn(_Body):
    account_id: int
    to: Annotated[list[Address], Field(min_length=1, max_length=50)]
    subject: Annotated[str, StringConstraints(max_length=998)] | None = None
    body: Annotated[str, StringConstraints(min_length=1, max_length=200_000)]
    in_reply_to: Annotated[str, StringConstraints(max_length=998)] | None = None


@api_router.post("/send")
def post_send(conn: Conn, principal: Principal, request: Request, body: SendIn) -> JSONResponse:
    """Send a message from an account the agent has a draft or send grant on (the `send` scope): 200 sent, 202 held
    for your approval, 403 refused, each with the reason."""
    status, answer = send(_env(request), conn, principal, body.account_id,
                          core.Message(tuple(body.to), body.body, body.subject, body.in_reply_to), getattr(request.state, "in_run", None))
    return JSONResponse(answer, status_code=status)
