"""Rules that mark mail and calendar events #private (ADR 0066's part 3c amendment, migration 0133).

A message or an event can't carry a tag, so you mark them by rule (`private_rule`):
- **mail:** every message in one folder, label or channel of an account (its resource) is #private, and so is the same
  message (its Message-ID) in the account's other folders, as Gmail shows a label as a folder beside the inbox that
  holds the same message. A message without a Message-ID, in an account with a rule, can't be told apart: it's #private
  (fail closed). Within the account only: a rule goes with its account (ON DELETE CASCADE), so deleting an account can
  never show another's messages. `MESSAGE`, a condition on `item i`, is the one test, read in SQL where the messages are;
- **events:** a calendar, a keyword in the title (any case), or both: that calendar's events with it (`events`).

A #private item is `private` whatever its source's level (an account's, a calendar's): **hidden** from every run, and
every agent's own token, that's handed less than `private` (loam.agents.handable: a run's clearance under its ceiling;
outside a run, what its definition reads); **left out of lists** for a run that may read `private` but isn't there yet
(`leaves_out`), so working in a mailbox or a calendar doesn't raise it; **handed** by its id, as a search hit or an
inbox item, and the run raised to `private` before the answer leaves. The choke points: loam.inbound (every message an
agent reads), loam.integrations.api's `_within` (every event), loam.inbox.read_at (an item's excerpt), loam.memory
(your words from a message, kept at `private`), loam.search's hits, the briefing's events.

Matched as it's read, never stored on the item: a rule counts from the moment it's added, and nothing a sync forgets
fails open. What outlives the item is marked as well, only ever raised: memory's copy of your words (`mark_kept`) and an
inbox item on it (`mark_items`), so it stays hidden once its message is purged or its event gone; a ruled copy of a
message is kept while an unruled copy, whose mark it is, still is (`UNRULED_COPY`). A forgotten rule leaves an item at
its source's level (the accepted limit).

**Changing the rules is yours** (`/ui/api/private-rules`): adding one, or changing one so it matches everything it did
and more, is free, as it only narrows what agents see; removing one, or changing it so it matches less, takes a fresh
code (ADR 0061), as it widens it. Every change is audited in destination_log under loam's own id
(`private_rules.<id>`).
"""

import json
import sqlite3
import unicodedata
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from loam import agents, auth, db, levels, secrets
from loam.errors import Invalid, NotFound
from loam.http import get_db
from loam.integrations import core, store

PRIVATE = levels.rank("private")
RULES_MAX = 200
CODE_NEEDED = levels.RULE_CODE_NEEDED

# Whether the message `i` (an item of a channel account's resource) is #private, by a rule of its own account: on its own
# folder; on a folder that holds the same message (its Message-ID); or it has no Message-ID, so it can't be told apart
# from one in the ruled folder (fail closed). The Message-ID's expression is item_message_id's (migration 0050).
MESSAGE = (
    "EXISTS (SELECT 1 FROM private_rule r JOIN integration_source rs ON rs.id = r.source_id JOIN integration_source s ON s.id = i.source_id"
    " WHERE r.kind = 'mail' AND rs.integration_id = s.integration_id AND (r.source_id = i.source_id"
    "  OR json_extract(i.data_json, '$.message_id') IS NULL"
    "  OR EXISTS (SELECT 1 FROM item o WHERE o.source_id = r.source_id AND o.item_type = 'message'"
    "   AND json_extract(o.data_json, '$.message_id') = json_extract(i.data_json, '$.message_id'))))"
)


RULED_SOURCES = "SELECT source_id FROM private_rule WHERE kind = 'mail'"  # the folders, labels and channels a rule names
# Whether the message `item` (the outer query's row) has a copy (its Message-ID) in a folder of its own account that no
# rule marks: a ruled copy is kept past its 30 days while one is, as it's that copy's mark (loam.gateway.purge).
UNRULED_COPY = (
    "EXISTS (SELECT 1 FROM item o JOIN integration_source os ON os.id = o.source_id JOIN integration_source s ON s.id = item.source_id"
    " WHERE os.integration_id = s.integration_id AND o.id != item.id AND o.item_type = 'message'"
    f" AND o.source_id NOT IN ({RULED_SOURCES})"
    " AND json_extract(o.data_json, '$.message_id') = json_extract(item.data_json, '$.message_id'))"
)


def _fold(text: str | None) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def messages(conn: sqlite3.Connection, item_ids) -> set[int]:
    """Of these items, the #private messages (`MESSAGE`)."""
    ids = list(item_ids)
    if not ids:
        return set()
    return {r[0] for r in conn.execute(f"SELECT i.id FROM item i WHERE i.id IN (SELECT value FROM json_each(?)) AND {MESSAGE}", (json.dumps(ids),))}


def mark_kept(conn: sqlite3.Connection, item_ids) -> None:
    """After a sync stored these messages, inside its write: your words memory kept of any of them that's #private now,
    and of every copy of it (its Message-ID) in another folder, are marked `private` (memory_message, memory), and so
    are the inbox items on them (`mark_items`). A mark is only ever raised. Why: a sync reads an account's folders in
    turn, so a Gmail message's inbox copy may wake an agent and be kept before its labelled copy, which makes it
    #private, comes in; `_wake` never wakes an agent below `private` for one it knows is #private already."""
    if conn.execute("SELECT 1 FROM private_rule WHERE kind = 'mail'").fetchone() is None:
        return
    ids = json.dumps(sorted(item_ids))
    copies = [r[0] for r in conn.execute(
        "SELECT o.id FROM item o WHERE o.item_type = 'message' AND (o.id IN (SELECT value FROM json_each(?))"
        " OR json_extract(o.data_json, '$.message_id') IN (SELECT json_extract(i.data_json, '$.message_id') FROM item i"
        "  WHERE i.id IN (SELECT value FROM json_each(?))))", (ids, ids))]
    if marked := messages(conn, copies):
        kept = {"ids": json.dumps(sorted(marked)), "private": PRIVATE}
        conn.execute("UPDATE memory_message SET level = :private WHERE level < :private AND message_id IN (SELECT value FROM json_each(:ids))", kept)
        conn.execute("UPDATE memory SET level = :private WHERE level < :private AND message_id IN (SELECT value FROM json_each(:ids))", kept)
        _raise_items(conn, marked)


def _raise_items(conn: sqlite3.Connection, marked: set[int]) -> None:
    conn.execute("UPDATE inbox_item SET level = :private WHERE level < :private AND (message_id IN (SELECT value FROM json_each(:ids))"
                 " OR event_id IN (SELECT value FROM json_each(:ids)))", {"ids": json.dumps(sorted(marked)), "private": PRIVATE})


def mark_items(conn: sqlite3.Connection, message_ids=(), event_ids=()) -> None:
    """Inside a write: the inbox items on any of these messages or events that's #private now are stored at `private`,
    only ever raised, so an item stays hidden once its message is purged or its event deleted or out of the sync
    window (loam.inbox.read_at reads the higher of that and the rules now). Called where an item or a rule is made: a
    sync's messages (`mark_kept`), an event's mentions (loam.inbox), a rule added or changed (every item)."""
    event_ids = list(event_ids)
    rows = conn.execute("SELECT id, source_id, title FROM item WHERE id IN (SELECT value FROM json_each(?))",
                        (json.dumps(event_ids),)).fetchall() if event_ids else []
    if marked := messages(conn, message_ids) | events(conn, rows):
        _raise_items(conn, marked)


def _mark_every_item(conn: sqlite3.Connection) -> None:
    """A rule added or changed: every inbox item it matches now, raised (`mark_items`)."""
    rows = conn.execute("SELECT message_id, event_id FROM inbox_item WHERE level < ? AND (message_id IS NOT NULL OR event_id IS NOT NULL)",
                        (PRIVATE,)).fetchall()
    mark_items(conn, {r[0] for r in rows if r[0] is not None}, {r[1] for r in rows if r[1] is not None})


def matches(rule: sqlite3.Row | dict, source_id: int, title: str | None) -> bool:
    """Whether an event rule matches an event in calendar `source_id` titled `title`."""
    return (rule["source_id"] is None or rule["source_id"] == source_id) and (rule["keyword"] is None or _fold(rule["keyword"]) in _fold(title))


def events(conn: sqlite3.Connection, rows) -> set[int]:
    """Of these events (item rows with their `source_id` and `title`), the ids of the #private ones."""
    rules = conn.execute("SELECT source_id, keyword FROM private_rule WHERE kind = 'event'").fetchall()
    return {r["id"] for r in rows if any(matches(x, r["source_id"], r["title"]) for x in rules)} if rules else set()


def titled(conn: sqlite3.Connection, source_id: int, title: str | None) -> bool:
    """Whether an event titled `title` in calendar `source_id` would be #private: what a time-block's title is asked
    before it goes to a calendar others may read ("Busy" instead)."""
    return any(matches(x, source_id, title) for x in conn.execute("SELECT source_id, keyword FROM private_rule WHERE kind = 'event'"))


def linked_goals(conn: sqlite3.Connection) -> set[str]:
    """The goals linked to a #private event: a shared feed shows them as "Busy" (loam.feeds)."""
    rows = conn.execute("SELECT i.id, i.source_id, i.title, l.goal_id FROM item_goal_link l"
                        " JOIN item i ON i.source_id = l.source_id AND i.remote_key = l.remote_key WHERE i.item_type = 'event'").fetchall()
    ruled = events(conn, rows)
    return {r["goal_id"] for r in rows if r["id"] in ruled}


def shows(conn: sqlite3.Connection, principal: int, run_id: int | None) -> bool:
    """Whether `principal` is handed #private messages and events at all: you; an agent handed `private` (its run's
    clearance under the ceiling; outside a run, what its definition reads, as nothing would hold more)."""
    return principal <= agents.OWNER_ID or agents.handable(conn, principal, run_id) >= PRIVATE


def leaves_out(conn: sqlite3.Connection, principal: int, run_id: int | None) -> bool:
    """Whether a list leaves #private messages and events out for `principal`: it isn't handed them (`shows`), or it's a
    run not yet at `private`, which a list mustn't raise (agents.below_private)."""
    return not shows(conn, principal, run_id) or agents.below_private(conn, run_id)


# --- the rules: yours, in Settings → Sources ------------------------------------------------------------------------

owner_router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mail", "event"]
    source_id: int | None = None  # mail: the folder, label or channel; event: the calendar, or none for every one
    keyword: Keyword | None = None  # event: in the title, any case


class RulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: int | None = None
    keyword: Keyword | None = None
    code: auth.Code = ""  # the fresh code a change that matches less takes (ADR 0061)


def _source(conn: sqlite3.Connection, kind: str, source_id: int | None) -> sqlite3.Row | None:
    """The rule's source, checked: a mail rule's a resource of a channel account; an event rule's a calendar, or none."""
    if source_id is None:
        return None
    row = conn.execute("SELECT s.*, g.kind AS connector, g.name AS integration FROM integration_source s"
                       " JOIN integration g ON g.id = s.integration_id WHERE s.id = ?", (source_id,)).fetchone()
    connector = core.KINDS.get(row["connector"]) if row is not None else None
    if kind == "mail" and (connector is None or not core.is_channel(connector) or agents.account(conn, row["integration_id"]) is None):
        raise Invalid("source_id: not a folder, label or channel of one of your accounts")
    if kind == "event" and (connector is None or connector.item_type != "event"):
        raise Invalid("source_id: not one of your calendars")
    return row


def _checked(conn: sqlite3.Connection, kind: str, source_id: int | None, keyword: str | None) -> None:
    _source(conn, kind, source_id)
    if kind == "mail" and (source_id is None or keyword is not None):
        raise Invalid("A mail rule is a folder, label or channel (source_id), with no keyword")
    if kind == "event" and source_id is None and keyword is None:
        raise Invalid("An event rule needs a calendar (source_id), a keyword, or both")


def _json(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    source = conn.execute("SELECT s.name, s.integration_id, g.name AS integration FROM integration_source s"
                          " JOIN integration g ON g.id = s.integration_id WHERE s.id = ?", (row["source_id"],)).fetchone() if row["source_id"] else None
    return {"id": row["id"], "kind": row["kind"], "source_id": row["source_id"], "keyword": row["keyword"], "created_at": row["created_at"],
            "source": source["name"] if source else None, "integration_id": source["integration_id"] if source else None,
            "integration": source["integration"] if source else None}


def _get(conn: sqlite3.Connection, rule_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM private_rule WHERE id = ?", (rule_id,)).fetchone()
    if row is None:
        raise NotFound("No such rule")
    return row


def covers(new: dict, old: sqlite3.Row | dict) -> bool:
    """Whether rule `new` matches every item `old` does (a change that needs no code): the same folder for mail; for an
    event, the same calendar or every one, and no keyword or one the old keyword holds (any case)."""
    if new["source_id"] is not None and new["source_id"] != old["source_id"]:
        return False
    return new["keyword"] is None or (old["keyword"] is not None and _fold(new["keyword"]) in _fold(old["keyword"]))


def _audit(conn: sqlite3.Connection, request: Request, session: sqlite3.Row, action: str, fields: list[str]) -> None:
    secrets.audit_destination(conn, levels.OWN_ID, levels.OWN_NAME, action, fields, auth.client_ip(request), session["id_hash"][:16])


def choices(conn: sqlite3.Connection) -> dict:
    """What a rule may name: every account's folders, labels and channels, and every calendar, by name."""
    rows = conn.execute("SELECT s.id, s.name, s.integration_id, g.name AS integration, g.kind FROM integration_source s"
                        " JOIN integration g ON g.id = s.integration_id ORDER BY g.name, s.name, s.id").fetchall()
    out: dict[str, list] = {"mail": [], "event": []}
    for r in rows:
        kind = core.KINDS.get(r["kind"])
        if kind is not None and core.is_channel(kind) and agents.account(conn, r["integration_id"]) is not None:
            out["mail"].append({"source_id": r["id"], "name": r["name"], "integration": r["integration"]})
        elif kind is not None and kind.item_type == "event":
            out["event"].append({"source_id": r["id"], "name": r["name"], "integration": r["integration"]})
    return out


@owner_router.get("/private-rules")
def get_rules(conn: Conn) -> dict:
    """Your rules, oldest first, and what a new one may name (`choices`)."""
    rows = conn.execute("SELECT * FROM private_rule ORDER BY id").fetchall()
    return {"rules": [_json(conn, r) for r in rows], "choices": choices(conn)}


@owner_router.post("/private-rules", status_code=201)
def post_rule(conn: Conn, request: Request, session: auth.Session, body: RuleIn) -> dict:
    """A new rule: free, as it only hides more from agents. The same rule twice is `422`."""
    _checked(conn, body.kind, body.source_id, body.keyword)
    with db.write(conn):
        if conn.execute("SELECT count(*) FROM private_rule").fetchone()[0] >= RULES_MAX:
            raise Invalid(f"At most {RULES_MAX} rules")
        if any(_fold(r["keyword"]) == _fold(body.keyword) for r in conn.execute(
                "SELECT keyword FROM private_rule WHERE kind = ? AND source_id IS ?", (body.kind, body.source_id))):
            raise Invalid("That rule is there already")
        rule_id = conn.execute("INSERT INTO private_rule (kind, source_id, keyword, created_at) VALUES (?, ?, ?, ?)",
                               (body.kind, body.source_id, body.keyword, store.now_iso())).lastrowid
        _audit(conn, request, session, "created", [f"private_rules.{rule_id}"])
        _mark_every_item(conn)
    return _json(conn, _get(conn, rule_id))


@owner_router.patch("/private-rules/{rule_id}")
def patch_rule(conn: Conn, request: Request, session: auth.Session, rule_id: int, body: RulePatch) -> dict:
    """A rule changed: free when it still matches everything it did (`covers`), else a fresh code, worked out again in
    the write. Its kind stays."""
    sent = body.model_dump(exclude_unset=True, exclude={"code"})
    row = _get(conn, rule_id)
    new = {"source_id": row["source_id"], "keyword": row["keyword"]} | sent
    _checked(conn, row["kind"], new["source_id"], new["keyword"])
    step = auth.code_if_needed(conn, request, body.code, not covers(new, row), f"A #private rule ({rule_id}) changed to match less", CODE_NEEDED)
    with db.write(conn):
        row = _get(conn, rule_id)
        auth.claim_if_needed(conn, step, not covers(new, row), CODE_NEEDED)
        if changed := [k for k in ("source_id", "keyword") if new[k] != row[k]]:
            conn.execute("UPDATE private_rule SET source_id = ?, keyword = ? WHERE id = ?", (new["source_id"], new["keyword"], rule_id))
            _audit(conn, request, session, "changed", [f"private_rules.{rule_id}.{k}" for k in changed])
            _mark_every_item(conn)  # what it matches now is raised
    return _json(conn, _get(conn, rule_id))


class RuleRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: auth.Code = ""  # the fresh code removing a rule takes (ADR 0061)


@owner_router.delete("/private-rules/{rule_id}", status_code=204)
def delete_rule(conn: Conn, request: Request, session: auth.Session, rule_id: int, body: RuleRemove | None = None) -> Response:
    """A rule removed: always a fresh code (`{"code"}` in the body, never the URL), as agents may then read what it hid."""
    _get(conn, rule_id)
    step = auth.code_if_needed(conn, request, body.code if body else "", True, f"A #private rule ({rule_id}) removed", CODE_NEEDED)
    with db.write(conn):
        _get(conn, rule_id)
        auth.claim_if_needed(conn, step, True, CODE_NEEDED)
        conn.execute("DELETE FROM private_rule WHERE id = ?", (rule_id,))
        _audit(conn, request, session, "changed", [f"private_rules.{rule_id}.removed"])
    return Response(status_code=204)
