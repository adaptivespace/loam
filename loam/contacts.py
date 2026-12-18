"""Contacts: a person with their contact details, the context of the relationship and a history, tagged with the
planner's own tags. Plain functions plus the routers.

loam is the store and starts empty (the Markdown CRM stays where it is: ADR 0008). A contact's history is
one entry per contact moment, a day and a short text; its last contact is its newest entry's day, so there's nothing
else to keep up to date. Tags are the planner's (loam.tags): the same tag table, the same names and badges, and a tag
stays while a goal or a contact carries it.

Contacts are other people's personal data, so they're a scope of their own (`contacts`, off for every agent until you
tick it; it needs read). Every route checks it on top of read or write. An agent may change or delete only history
entries it wrote, as with comments; deleting a contact is yours alone (/ui/api only), for good, with its history.
Context and entries are stored verbatim; agent-written ones are untrusted, so the SPA sanitises Markdown it renders.

Contacts from notes: `log_moment` is one call for an agent that read about someone in a note, a meeting, a
message or a goal. loam finds the contact by a fixed rule (`match`, no model), or creates it; adds the entry with its
`source`, once (a note read again at another version too); and adds the tag (work or personal), never removing one.
It never touches context_md. A name that could be more than one contact, or an email and a name that disagree, write
nothing: the moment waits in your Inbox as a contact decision (`contact_review`, ADR 0065) until you settle it, unless
the agent says it will pick the contact itself (`ask_owner` false: 409 with the candidates). The same moment asked
again while it waits is the same decision, and once you settled it, it answers from what you decided.

An agent's change to a contact (ADR 0065): what only adds applies at once (a detail that was empty, text added
at the end of the context, a tag added); every overwrite or removal waits in your Inbox as a `change` decision, before
and after, until you apply or dismiss it (`hold`). An agent may hold its whole change (`ask_owner`). Yours never wait.
No new
restriction: a contact write goes only where your contacts' level is at or above the run's (agents.check_own_write,
ADR 0066), and reading contacts puts an agent at their level, as anything else in a contact does.

A contact's id outlives it (ADR 0065): a merged-away contact's id is an alias of the contact kept, a
deleted one's a tombstone (`contact_alias`). Every read and write by id resolves through them (`resolve`), so an id an
agent remembered still works, and none is ever a contact's again: a create with one is `409 gone`.

Merging two contacts, and undoing a merge, are loam.contact_merge's.
"""

import json
import re
import sqlite3
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from loam import agents, db, goals, levels, run_changes, tags
from loam.errors import Invalid, NotFound
from loam.http import ERROR_MAX, LOG_PAGE, ApiError, budget, fill, get_db, get_principal, get_today, utf8_max

LIST_MAX = 500


def _printable(text: str) -> str:
    # Control and format characters (category C*, e.g. the bidi override U+202E) could disguise a name or an address.
    if any(unicodedata.category(c)[0] == "C" for c in text):
        raise ValueError("must not contain control or invisible characters")
    return text


# A contact with its last contact, its count of entries, and of those with a source ("From notes").
SELECT = ("SELECT c.*, (SELECT max(day) FROM contact_entry e WHERE e.contact_id = c.id) AS last_contact,"
          " (SELECT count(*) FROM contact_entry e WHERE e.contact_id = c.id) AS entry_count,"
          " (SELECT count(*) FROM contact_entry e WHERE e.contact_id = c.id AND e.source IS NOT NULL) AS sourced_count FROM contact c")


def _get(conn: sqlite3.Connection, contact_id: str) -> sqlite3.Row:
    """A contact by its own id: `resolve` an id that came from outside first."""
    row = conn.execute(f"{SELECT} WHERE c.id = ?", (contact_id,)).fetchone()
    if row is None:
        raise NotFound(f"Contact {contact_id} not found")
    return row


GONE = "This contact was deleted, or merged into another that was deleted since: its id names no contact any more."


def resolve(conn: sqlite3.Connection, contact_id: str) -> str:
    """The id of the contact `contact_id` names now: its own, or the contact it was merged into (one hop: an alias
    never points at another). 404 for an id no contact ever had; 404 gone for a deleted contact's (its tombstone) or for
    one merged into a contact deleted since. Contacts deleted before aliases existed (migration 120) left no tombstone:
    their ids are a plain 404."""
    if conn.execute("SELECT 1 FROM contact WHERE id = ?", (contact_id,)).fetchone():
        return contact_id
    alias = conn.execute("SELECT contact_id FROM contact_alias WHERE id = ?", (contact_id,)).fetchone()
    if alias is None:
        raise NotFound(f"Contact {contact_id} not found")
    if alias[0] is None:
        raise ApiError(404, "gone", GONE)
    return alias[0]


def merged_into(conn: sqlite3.Connection, contact_id: str) -> str | None:
    """The name of the contact this id was merged into, while that one is there; else None."""
    row = conn.execute("SELECT c.name FROM contact_alias a JOIN contact c ON c.id = a.contact_id WHERE a.id = ?", (contact_id,)).fetchone()
    return row[0] if row is not None else None


def live(conn: sqlite3.Connection, contact_id: str) -> str | None:
    """`resolve`, or None when the id names no contact now (its 404s); any other error still raises."""
    try:
        return resolve(conn, contact_id)
    except NotFound:
        return None
    except ApiError as e:
        if e.code != "gone":
            raise
        return None


def tags_of(conn: sqlite3.Connection, contact_ids: list[str]) -> dict[str, list[str]]:
    """Display names per contact, pinned tags first in pinned order, then the rest A–Z, as on goals."""
    out: dict[str, list[str]] = {c: [] for c in contact_ids}
    for r in conn.execute("SELECT ct.contact_id, t.display FROM contact_tag ct JOIN tag t ON t.id = ct.tag_id"
                          " ORDER BY t.pinned DESC, CASE WHEN t.pinned THEN t.sort END, t.key"):
        if r["contact_id"] in out:
            out[r["contact_id"]].append(r["display"])
    return out


def to_json(row: sqlite3.Row, tag_names: list[str], names: dict[int, str]) -> dict:
    return {k: row[k] for k in ("id", "name", "email", "phone", "company", "role", "context_md", "last_contact", "entry_count",
                                "sourced_count", "created_at", "modified_at", "created_by_id", "modified_by_id")} | {
        "tags": tag_names, "created_by": names[row["created_by_id"]], "modified_by": names[row["modified_by_id"]]}


def _set_tags(conn: sqlite3.Connection, contact_id: str, names: list[str]) -> None:
    """Make the contact's tags exactly `names`, by the planner's rules (#name, any case is one tag). Inside a write."""
    wanted = {tags.key(s): s for s in map(tags.clean, names)}
    conn.execute("DELETE FROM contact_tag WHERE contact_id = ?", (contact_id,))
    for spelling in wanted.values():
        conn.execute("INSERT INTO contact_tag (contact_id, tag_id) VALUES (?, ?)", (contact_id, tags.ensure(conn, spelling)))
    tags.drop_unused(conn)


def list_contacts(conn: sqlite3.Connection, q: str | None, tag_keys: list[str], limit: int) -> list[sqlite3.Row]:
    """Most recently in touch first (never: last), then by name. `q` matches name, company, email or phone, any case;
    `tag` any of the tags (OR, as on goals). A personal CRM is small: filtered here, not in SQL, so any script matches."""
    rows = conn.execute(SELECT + " ORDER BY c.id").fetchall()  # ties keep one order, so pages neither skip nor repeat
    if q:
        needle = q.casefold()
        rows = [r for r in rows if any(needle in (r[k] or "").casefold() for k in ("name", "company", "email", "phone"))]
    if tag_keys:
        keys = [tags.key(tags.clean(k)) for k in tag_keys]
        tagged = {r[0] for r in conn.execute(f"SELECT ct.contact_id FROM contact_tag ct JOIN tag t ON t.id = ct.tag_id"
                                             f" WHERE t.key IN ({','.join('?' * len(keys))})", keys)}
        rows = [r for r in rows if r["id"] in tagged]
    rows.sort(key=lambda r: r["name"].casefold())
    rows.sort(key=lambda r: r["last_contact"] or "", reverse=True)
    return rows[:limit]


CREATE_WAITING = ("Your owner is deciding who this is: a contact_moment of yours with this name waits in their Inbox. Nothing was"
                  " written. Don't create them yourself: the same contact_moment again answers their decision once they've made it.")


def create(conn: sqlite3.Connection, data: dict, principal: int) -> tuple[sqlite3.Row, bool]:
    """A client-supplied id makes a retried create harmless: returns (contact, created). An id that was a contact's,
    merged or deleted since, is `409 gone`, nothing written: a create isn't a read, so it never answers the kept one.
    An agent's create while its own match for that name (folded) waits for you is `409 waiting` with the decision's
    `review_id`, nothing written: the way round your decision `contact_moment`'s `409 waiting` shuts by id."""
    contact_id = data.get("id") or goals.new_ulid()
    now = goals.now_iso()
    with db.write(conn):
        if conn.execute("SELECT 1 FROM contact WHERE id = ?", (contact_id,)).fetchone():
            return _get(conn, contact_id), False
        if conn.execute("SELECT 1 FROM contact_alias WHERE id = ?", (contact_id,)).fetchone():
            raise ApiError(409, "gone", "This contact was merged into another, or deleted: its id is never a contact's again."
                                        " Nothing was written. Look for them with list_contacts, or create them without this id.")
        if principal != agents.OWNER_ID and (waiting := _match_waiting(conn, data["name"], principal)) is not None:
            raise ApiError(409, "waiting", CREATE_WAITING, extra={"review_id": waiting["id"]})
        conn.execute("INSERT INTO contact (id, name, email, phone, company, role, context_md, created_at, modified_at, created_by_id,"
                     " modified_by_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (contact_id, data["name"], data.get("email"), data.get("phone"), data.get("company"), data.get("role"),
                      data.get("context_md") or "", now, now, principal, principal))
        _set_tags(conn, contact_id, data.get("tags") or [])
        _check(conn, [contact_id])
    return _get(conn, contact_id), True


def _check(conn: sqlite3.Connection, contact_ids: list[str]) -> None:
    """loam's duplicate check for contacts whose name, email or company is new, inside their write (ADR 0065 §4)."""
    from loam import contact_merge  # merging reads contacts: imported here, not at the top
    contact_merge.check(conn, contact_ids)


def update(conn: sqlite3.Connection, contact_id: str, changes: dict, principal: int) -> sqlite3.Row:
    _get(conn, contact_id)
    fields = {k: changes[k] for k in ("name", "email", "phone", "company", "role", "context_md") if k in changes}
    with db.write(conn):
        if fields:
            conn.execute(f"UPDATE contact SET {', '.join(f'{k} = ?' for k in fields)}, modified_at = ?, modified_by_id = ? WHERE id = ?",
                         (*fields.values(), goals.now_iso(), principal, contact_id))
        if {"name", "email", "company"} & set(fields):
            _check(conn, [contact_id])  # against its groups, as it is now
        if "tags" in changes:
            _set_tags(conn, contact_id, changes["tags"])
            conn.execute("UPDATE contact SET modified_at = ?, modified_by_id = ? WHERE id = ?", (goals.now_iso(), principal, contact_id))
    return _get(conn, contact_id)


def delete(conn: sqlite3.Connection, contact_id: str) -> None:
    """For good, with its history and its tags; a tag nothing else carries goes too. Its id stays as a tombstone, so it
    is never a contact's again, and the aliases that pointed at it keep nothing of it but their ids. A held change or a
    suggested merge naming it can't be decided any more: settled `stale` in the same write. A retried delete succeeds;
    by a merged-away id it's `404 merged`, never resolved, so an old link can't delete the contact kept."""
    with db.write(conn):
        if conn.execute("SELECT 1 FROM contact WHERE id = ?", (contact_id,)).fetchone() is None:
            if (kept := merged_into(conn, contact_id)) is not None:
                raise ApiError(404, "merged", f"This contact was merged into {kept}: nothing was deleted. Open {kept} to delete them.")
            return  # deleted already, or never there
        # Before the row goes: the foreign key then nulls these aliases' contact_id, and nothing tells which were its. A
        # merge's snapshot naming the contact, or one merged into it, holds its details: cleared too (no undo then).
        named = [contact_id, *(r[0] for r in conn.execute("SELECT id FROM contact_alias WHERE contact_id = ?", (contact_id,)))]
        marks = ",".join("?" * len(named))
        conn.execute(f"UPDATE contact_merge SET snapshot_json = NULL WHERE kept_id IN ({marks}) OR removed_id IN ({marks})", named * 2)
        from loam import contact_memory  # it reads memory's switches: imported here, not at the top
        contact_memory.forget(conn, named)  # what memory holds of it, from your decisions (ADR 0065 §5)
        conn.execute("UPDATE contact_alias SET name = NULL, email = NULL WHERE contact_id = ?", (contact_id,))
        conn.execute("DELETE FROM contact WHERE id = ?", (contact_id,))  # entries and contact_tag cascade
        conn.execute("INSERT INTO contact_alias (id) VALUES (?)", (contact_id,))  # its tombstone
        tags.drop_unused(conn)
        conn.execute("UPDATE contact_review SET outcome = 'stale', settled_at = ? WHERE outcome IS NULL AND kind IN ('change', 'merge')"
                     " AND ? IN (subject_id, other_id)", (goals.now_iso(), contact_id))


# --- the history -----------------------------------------------------------------------------


def entry_json(row: sqlite3.Row, names: dict[int, str], conn: sqlite3.Connection | None = None) -> dict:
    """With `conn` (your session), also the source's `link` into the SPA, or `unlinked`: why it has none
    (source_link); an agent gets the source alone."""
    source = json.loads(row["source"]) if row["source"] else None
    link, why = source_link(conn, source) if conn is not None else (None, None)
    return {k: row[k] for k in ("id", "contact_id", "day", "text", "author_id", "created_at", "edited_at")} | {
        "author": names[row["author_id"]], "source": source} | ({"link": link, "unlinked": why} if conn is not None else {})


def history(conn: sqlite3.Connection, contact_id: str, limit: int = LOG_PAGE, before: str | None = None) -> list[sqlite3.Row]:
    """Newest first: by day, then by when it was written. The latest `limit`, or those after entry `before`'s position in
    that order: one added or deleted above it moves nothing below, but an entry whose day is edited meanwhile may move
    across it (the UI leaves out one it shows already). 404 for an entry that isn't this contact's (deleted since)."""
    _get(conn, contact_id)
    after, at = "", ()
    if before is not None:
        cursor = _entry(conn, before)
        if cursor["contact_id"] != contact_id:
            raise NotFound(f"History entry {before} not found")
        after, at = "AND (day, created_at, id) < (?, ?, ?)", (cursor["day"], cursor["created_at"], cursor["id"])
    return conn.execute(f"SELECT * FROM contact_entry WHERE contact_id = ? {after} ORDER BY day DESC, created_at DESC, id DESC LIMIT ?",
                        (contact_id, *at, limit)).fetchall()


def _entry(conn: sqlite3.Connection, entry_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM contact_entry WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise NotFound(f"History entry {entry_id} not found")
    return row


def _mine(row: sqlite3.Row, principal: int) -> None:
    """You change any entry; an agent only its own, by id, as with comments."""
    if principal != agents.OWNER_ID and row["author_id"] != principal:
        raise ApiError(403, "forbidden", "Only the entry's author can change it")


def add_entry(conn: sqlite3.Connection, contact_id: str, day: date, text: str, principal: int, entry_id: str | None = None) -> tuple[sqlite3.Row, bool]:
    _get(conn, contact_id)
    entry_id = entry_id or goals.new_ulid()
    if (existing := conn.execute("SELECT * FROM contact_entry WHERE id = ?", (entry_id,)).fetchone()) is not None:
        return existing, False
    with db.write(conn):
        conn.execute("INSERT INTO contact_entry (id, contact_id, day, text, author_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (entry_id, contact_id, day.isoformat(), text, principal, goals.now_iso()))
    return _entry(conn, entry_id), True


def edit_entry(conn: sqlite3.Connection, entry_id: str, changes: dict, principal: int) -> sqlite3.Row:
    _mine(_entry(conn, entry_id), principal)
    fields = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in changes.items() if k in ("day", "text")}
    with db.write(conn):
        conn.execute(f"UPDATE contact_entry SET {', '.join(f'{k} = ?' for k in fields)}, edited_at = ? WHERE id = ?",
                     (*fields.values(), goals.now_iso(), entry_id))
    return _entry(conn, entry_id)


def remove_entry(conn: sqlite3.Connection, entry_id: str, principal: int) -> None:
    row = conn.execute("SELECT * FROM contact_entry WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        return  # already gone: a retried delete succeeds
    _mine(row, principal)
    with db.write(conn):
        conn.execute("DELETE FROM contact_entry WHERE id = ?", (entry_id,))


# --- contacts from notes ------------------------------------------------------------


# Letters that keep their stroke without accents, as their plain letters, so `Đorđe` is `dorde` (contacts.ts files them so).
_STROKES = str.maketrans({"đ": "d", "ð": "d", "ł": "l", "ø": "o", "æ": "ae", "œ": "oe", "þ": "th", "ı": "i"})
_WORD = re.compile(r"\w+")


def fold(name: str) -> list[str]:
    """A name as matching reads it: its words, any case, without accents (Č is c, ß is ss), punctuation aside. So
    `Ana-Marija Novák` is ana, marija, novak, and `Ana N.` is ana, n."""
    text = "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c))
    return _WORD.findall(text.translate(_STROKES))


def _one_letter(a: str, b: str) -> bool:
    """Two different words one letter apart: one added, dropped or changed (Novak and Novac, Ana and Anna). Never a
    word of one or two letters: there one letter is most of the word, so Li and Lu, Jo and Bo, A and B are
    other people, and Le isn't Lee. An initial is `_initial`'s, not this."""
    if min(len(a), len(b)) <= 2:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    short, long = sorted((a, b), key=len)
    return len(long) - len(short) == 1 and any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _initial(a: str, b: str) -> bool:
    """One of them is the other's initial: n and novak."""
    return (len(a) == 1 < len(b) and b[0] == a) or (len(b) == 1 < len(a) and a[0] == b)


def close(given: list[str], theirs: list[str]) -> bool:
    """Whether two folded names, not the same, could be one person: one has a word more (Ana and Ana Novak, Novak and
    Ana Novak, Ana Novak and Ana Maria Novak); or they have as many words, and every word that differs is the other's
    initial (Ana N. and Ana Novak, A. Novak and Ana Novak); or exactly one word differs, by one letter, both words of
    three letters or more (Ana Novac and Ana Novak). Nothing else: Ana Smith isn't close to Ana Novak, nor Tom Li to
    Tom Lu, nor A. Smith to B. Smith."""
    if not given or not theirs or given == theirs:
        return False
    if abs(len(given) - len(theirs)) == 1:
        short, long = sorted((given, theirs), key=len)
        return any(long[:i] + long[i + 1:] == short for i in range(len(long)))
    if len(given) != len(theirs):
        return False
    differ = [(a, b) for a, b in zip(given, theirs) if a != b]
    return all(_initial(a, b) for a, b in differ) or (len(differ) == 1 and _one_letter(*differ[0]))


def match(conn: sqlite3.Connection, name: str, email: str | None) -> tuple[str, list[sqlite3.Row]]:
    """Who a moment is about, by the rule docs/API.md gives in words, with the contacts found, in folded-name order:
    `email`: the contacts with that address, any case, each with a name the same as the one given or close to it;
    else `name`: the contacts whose folded name (`fold`) is the one given, none of them with another email than one
    given; else `close` (`close`); else `none`. `differs`: an email found under another name, or a name found with
    another email: candidates, never the contact (fail safe). One contact by `email` or `name` is the contact; anything
    else found is the candidates, so one found only by `close` never is.
    A contact's names and emails are its own and those of the aliases merged into it (ADR 0065): found through any of
    them, or several, it's one contact. An alias of a deleted contact kept neither, so it finds nothing."""
    rows = sorted(conn.execute(SELECT).fetchall(), key=lambda r: (fold(r["name"]), r["id"]))
    names = {r["id"]: [fold(r["name"])] for r in rows}
    emails = {r["id"]: {(r["email"] or "").strip().casefold()} - {""} for r in rows}
    for a in conn.execute("SELECT contact_id, name, email FROM contact_alias WHERE contact_id IS NOT NULL"):
        if a["name"]:
            names[a["contact_id"]].append(fold(a["name"]))
        if address := (a["email"] or "").strip().casefold():
            emails[a["contact_id"]].add(address)
    given = fold(name)
    wanted = (email or "").strip().casefold()
    if wanted and (found := [r for r in rows if wanted in emails[r["id"]]]):
        same = all(any(n == given or close(given, n) for n in names[r["id"]]) for r in found)
        return ("email" if same else "differs"), found
    if found := [r for r in rows if given in names[r["id"]]]:
        # The given email matched none of them (above), so any email one of them has is another one.
        return ("differs" if wanted and any(emails[r["id"]] for r in found) else "name"), found
    found = [r for r in rows if any(close(given, n) for n in names[r["id"]])]
    return ("close", found) if found else ("none", [])


def source_key(source: str) -> str:
    """A stored source without its version: what tells a moment read again from the same note (a daily note changes all
    day, and its blob sha with it) from a new one. Only a note has a version (`sha`)."""
    return json.dumps({k: v for k, v in json.loads(source).items() if k != "sha"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _note(vault_id: int, path: str) -> str:
    return f"#/knowledge/{vault_id}/n/{quote(path, safe='')}"


def source_link(conn: sqlite3.Connection, source: dict | None) -> tuple[str | None, str | None]:
    """(where a source opens in the SPA, why it opens nowhere): (link, None), or (None, a reason in words), or
    (None, None) for a goal, which the SPA opens on the board by its id.
    - a note: in Knowledge, at its path; moved since (its path gone, the same blob at another), at that one;
    - a meeting: at the note its Granola meeting was filed as, by its granola_id, so a moved one too;
    - a message: in the message view (#/messages/<id>) while loam has it, or the copy it keeps while an entry links it."""
    kind = source["kind"] if source else None
    if kind == "note":
        here = conn.execute("SELECT 1 FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ?"
                            " AND i.item_type = 'note' AND i.remote_key = ?", (source["vault_id"], source["path"])).fetchone()
        if here:
            return _note(source["vault_id"], source["path"]), None
        moved = conn.execute("SELECT i.remote_key FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ?"
                             " AND i.item_type = 'note' AND i.etag = ? ORDER BY i.id LIMIT 1", (source["vault_id"], source.get("sha"))).fetchone()
        if moved:
            return _note(source["vault_id"], moved[0]), None
        return None, "The note isn't in loam any more: it was moved and changed, or deleted, or its vault is gone"
    if kind == "meeting":
        # staff-engineer: json_extract scans every note item once per entry shown; fine at a few thousand notes. If meetings
        # grow, an expression index on the granola_id (item, json_extract(data_json, '$.frontmatter.granola_id')) fixes it.
        row = conn.execute("SELECT s.integration_id, i.remote_key FROM item i JOIN integration_source s ON s.id = i.source_id"
                           " WHERE i.item_type = 'note' AND json_extract(i.data_json, '$.frontmatter.granola_id') = ? ORDER BY i.id LIMIT 1",
                           (source["id"],)).fetchone()
        return (_note(row[0], row[1]), None) if row else (None, "No note in your vaults was filed from this meeting yet")
    if kind == "message":
        there = conn.execute("SELECT 1 FROM item WHERE id = ? AND item_type = 'message' UNION ALL SELECT 1 FROM kept_message WHERE item_id = ?",
                             (source["id"], source["id"])).fetchone()
        return (f"#/messages/{source['id']}", None) if there else \
            (None, "loam no longer has this message (past its 30 days, or deleted at the source), and no copy was kept")
    return None, None


def link_of(conn: sqlite3.Connection, source: dict | None) -> str | None:
    """Where a source opens in the SPA, or None (source_link)."""
    return source_link(conn, source)[0]


def _land(conn: sqlite3.Connection, moment: dict, contact_id: str | None, author: int) -> tuple[sqlite3.Row, sqlite3.Row, bool, list[str]]:
    """The moment on a contact, inside a write: on a new contact with its details and tag when `contact_id` is None,
    else with the tag added if it's missing. One entry per (contact, source without its version, text): there already,
    nothing changes. Returns the contact, the entry, whether it was added, and the tags added."""
    source, key, now = moment["source"], source_key(moment["source"]), goals.now_iso()
    if contact_id is None:
        contact_id = goals.new_ulid()
        conn.execute("INSERT INTO contact (id, name, email, company, created_at, modified_at, created_by_id, modified_by_id)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (contact_id, moment["name"], moment.get("email") or None, moment.get("company") or None, now, now, author, author))
        _check(conn, [contact_id])
    elif (there := conn.execute("SELECT * FROM contact_entry WHERE contact_id = ? AND source_key = ? AND text = ?",
                                (contact_id, key, moment["text"])).fetchone()) is not None:
        return _get(conn, contact_id), there, False, []
    added = conn.execute("INSERT OR IGNORE INTO contact_tag (contact_id, tag_id) VALUES (?, ?)",
                         (contact_id, tags.ensure(conn, moment["tag"]))).rowcount
    if added:
        conn.execute("UPDATE contact SET modified_at = ?, modified_by_id = ? WHERE id = ?", (now, author, contact_id))
    entry_id = goals.new_ulid()
    conn.execute("INSERT INTO contact_entry (id, contact_id, day, text, author_id, created_at, source, source_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (entry_id, contact_id, moment["day"], moment["text"], author, now, source, key))
    if (linked := json.loads(source)).get("kind") == "message":  # kept while the entry links it; its text after the write
        from loam import inbound  # inbound reads contacts' emails; imported here, not at the top
        inbound.keep_envelope(conn, linked["id"])
    return _get(conn, contact_id), _entry(conn, entry_id), True, [moment["tag"]] if added else []


def log_moment(conn: sqlite3.Connection, moment: dict, principal: int, contact_id: str | None = None, ask_owner: bool = True,
               run_id: int | None = None) -> dict:
    """A moment (MomentIn's fields, its day given and its source as stored) on `contact_id`, or on whom `match` finds,
    or on a new contact. Matching and writing are one transaction, so two calls for one new name make one contact.
    Returns {"matched", "contact", "entry", "added", "tags_added"}; or, when it could be more than one contact,
    {"candidates"} with nothing written and, with `ask_owner`, a decision waiting for you as well (the same one again
    while it waits), under "review", made in `run_id` when the call came from a run. The same moment you settled
    lately answers your decision first, whatever `contact_id` names or matching would find now ("matched": "owner",
    `ignored` when you ignored it), so no call goes round it. By `contact_id` while the same moment waits for you:
    {"waiting"}, nothing written."""
    with db.write(conn):
        if (decided := _decided(conn, moment, principal)) is not None:
            return decided
        if contact_id is not None:
            if (row := _waiting(conn, moment, principal)) is not None:
                return {"waiting": row}
            matched, found = "id", [_get(conn, resolve(conn, contact_id))]
        else:
            matched, found = match(conn, moment["name"], moment.get("email"))
        if len(found) > 1 or matched in ("close", "differs"):
            return {"candidates": found} | ({"review": ask(conn, moment, [r["id"] for r in found], principal, run_id)} if ask_owner else {})
        contact, entry, added, tags_added = _land(conn, moment, found[0]["id"] if found else None, principal)
    return {"matched": "created" if matched == "none" else matched, "contact": contact, "entry": entry, "added": added, "tags_added": tags_added}


# Contact decisions (ADR 0065): what an agent left to you waits in your Inbox, beside the unplanned work, as a row of
# `contact_review`. Only `match` (a moment that could be more than one contact) is made yet; `change` and `merge` come
# with their own pull requests. No agent reads one: an agent's call makes one and hears back its id, or, asking again
# once you settled it, your decision, never your note.


REVIEWS_MAX = 50  # waiting per agent, every kind together: past that, an agent asking in a loop is told to stop (429)
SETTLED_FOR = timedelta(days=30)  # a moment you settled this recently, asked again, answers from your decision


def _same_moment(moment: dict) -> tuple:
    """What makes two moments one review: all but the day, the source without its version (as `_land`'s entry)."""
    return tuple(sorted((k, source_key(v) if k == "source" else v) for k, v in moment.items() if k != "day"))


def _theirs(conn: sqlite3.Connection, moment: dict, principal: int, where: str, *args) -> list[sqlite3.Row]:
    """The agent's matches of this same moment, by `where`, newest first."""
    rows = conn.execute(f"SELECT * FROM contact_review WHERE kind = 'match' AND author_id = ? AND {where} ORDER BY id DESC", (principal, *args))
    return [r for r in rows if _same_moment(json.loads(r["moment_json"])) == _same_moment(moment)]


def _waiting(conn: sqlite3.Connection, moment: dict, principal: int) -> sqlite3.Row | None:
    """The agent's decision about this same moment that waits for you, if any."""
    return next(iter(_theirs(conn, moment, principal, "outcome IS NULL")), None)


def _decided(conn: sqlite3.Connection, moment: dict, principal: int) -> dict | None:
    """Your decision on this same moment from this agent, settled within SETTLED_FOR, as log_moment answers it: the
    contact and the entry it landed as (the entry None once deleted), or nothing for one you ignored. Never your note.
    None when there's none, or the contact it landed on is gone: then it's asked again."""
    since = (datetime.now(UTC) - SETTLED_FOR).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    row = next(iter(_theirs(conn, moment, principal, "outcome IS NOT NULL AND settled_at >= ?", since)), None)
    if row is None:
        return None
    answer = {"matched": "owner", "contact": None, "entry": None, "added": False, "tags_added": [], "ignored": row["outcome"] == "ignored"}
    if row["outcome"] == "ignored":
        return answer
    contact = conn.execute(f"{SELECT} WHERE c.id = ?", (live(conn, row["contact_id"]),)).fetchone()  # merged since: the one kept
    if contact is None:
        return None
    entry = conn.execute("SELECT * FROM contact_entry WHERE contact_id = ? AND source_key = ? AND text = ?",
                         (contact["id"], source_key(moment["source"]), moment["text"])).fetchone()
    return answer | {"contact": contact, "entry": entry}


def _match_waiting(conn: sqlite3.Connection, name: str, principal: int) -> sqlite3.Row | None:
    """The agent's oldest match waiting for you whose moment's name folds to `name`'s, if any. At most REVIEWS_MAX wait."""
    given = fold(name)
    rows = conn.execute("SELECT * FROM contact_review WHERE kind = 'match' AND author_id = ? AND outcome IS NULL ORDER BY id", (principal,))
    return next((r for r in rows if fold(json.loads(r["moment_json"])["name"]) == given), None)


def _room(conn: sqlite3.Connection, principal: int, instead: str) -> None:
    """429 when REVIEWS_MAX of the agent's decisions, of every kind, wait already; `instead` says what it can do."""
    if conn.execute("SELECT count(*) FROM contact_review WHERE author_id = ? AND outcome IS NULL", (principal,)).fetchone()[0] >= REVIEWS_MAX:
        raise ApiError(429, "too_many_reviews", f"{REVIEWS_MAX} of your questions already wait for your owner: {instead}")


def ask(conn: sqlite3.Connection, moment: dict, candidates: list[str], principal: int, run_id: int | None = None) -> sqlite3.Row:
    """A decision for you, inside a write, with the run that asked (`run_id`, for the record); the same moment from the
    same agent, while one waits, is that one (another day or a note read again included). At most REVIEWS_MAX of the
    agent's wait, of every kind."""
    if (row := _waiting(conn, moment, principal)) is not None:
        return row
    _room(conn, principal, "pick by contact_id instead, or wait until they've settled some")
    review_id = conn.execute("INSERT INTO contact_review (kind, moment_json, candidates_json, author_id, run_id, created_at)"
                             " VALUES ('match', ?, ?, ?, ?, ?)",
                             (json.dumps(moment, sort_keys=True, ensure_ascii=False, separators=(",", ":")), json.dumps(candidates),
                              principal, run_id, goals.now_iso())).lastrowid
    return _review(conn, review_id)


def _review(conn: sqlite3.Connection, review_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM contact_review WHERE id = ?", (review_id,)).fetchone()
    if row is None:
        raise NotFound(f"Review {review_id} not found")
    return row


SETTLED_SHOWN = 100  # the settled decisions `reviews` lists, newest first: the record, not an archive


def reviews(conn: sqlite3.Connection, state: str = "open") -> list[sqlite3.Row]:
    """The ones waiting for you, oldest first; or the latest SETTLED_SHOWN you settled, newest first."""
    if state == "open":
        return conn.execute("SELECT * FROM contact_review WHERE outcome IS NULL ORDER BY id").fetchall()
    return conn.execute("SELECT * FROM contact_review WHERE outcome IS NOT NULL ORDER BY settled_at DESC, id DESC LIMIT ?", (SETTLED_SHOWN,)).fetchall()


ACTIONS = {"match": {"add": "added", "create": "created", "ignore": "ignored"}, "change": {"apply": "applied", "dismiss": "dismissed"},
           "merge": {"dismiss": "dismissed"}}  # a suggested merge is merged by the merge route (contact_merge), with its review_id
STALE = "This change no longer applies: the contact changed since the agent asked, or is gone. Nothing was written."


def settle(conn: sqlite3.Connection, review_id: int, action: str, contact_id: str | None, note: str | None = None) -> sqlite3.Row:
    """Yours. A moment: `add` it to one of its candidates (its entry lands there; no two contacts are merged), `create`
    a new contact of it, or `ignore` it. A held change: `apply` it, all or nothing, only while every field still holds
    what it held when the agent asked (else it turns `stale`, nothing written, 409); or `dismiss` it. Ignoring and
    dismissing take a note of yours if you like. Written in the name of the agent that asked, as its words are; the
    settled row records that you decided. Settled that way already, nothing changes (a retry); another way, 409. What
    it teaches memory, if anything, in the same write (`_taught`)."""
    with db.write(conn):
        row = _review(conn, review_id)
        outcome = ACTIONS.get(row["kind"], {}).get(action)
        if outcome is None:
            raise Invalid(f"action: {action} doesn't settle a {row['kind']}")
        if note is not None and action not in ("ignore", "dismiss"):
            raise Invalid("note: only with ignore or dismiss")
        if row["outcome"] == "stale":
            raise ApiError(409, "stale", STALE)
        if row["outcome"] is not None:
            # A retry by a candidate merged away since names the contact the moment landed on, through its alias.
            if row["outcome"] == outcome and (action != "add" or row["contact_id"] in (contact_id, live(conn, contact_id))):
                return row
            raise ApiError(409, "settled", f"This one is settled already: {row['outcome']}")
        if action == "apply" and not _apply(conn, row):
            outcome = "stale"
        landed = None
        if action == "add":
            candidates = json.loads(row["candidates_json"])  # a candidate merged since is the contact kept, either way
            if contact_id not in candidates and live(conn, contact_id) not in {live(conn, c) for c in candidates} - {None}:
                raise Invalid("contact_id: not one of this moment's candidates")
            landed = _land(conn, json.loads(row["moment_json"]), resolve(conn, contact_id), row["author_id"])[0]["id"]
        elif action == "create":
            landed = _land(conn, json.loads(row["moment_json"]), None, row["author_id"])[0]["id"]
        conn.execute("UPDATE contact_review SET outcome = ?, contact_id = ?, note = ?, settled_at = ? WHERE id = ?",
                     (outcome, landed, note, goals.now_iso(), review_id))
        _taught(conn, row, outcome, landed, note)
    if outcome == "stale":  # recorded, then refused: the write above is kept
        raise ApiError(409, "stale", STALE)
    return _review(conn, review_id)


def _taught(conn: sqlite3.Connection, row: sqlite3.Row, outcome: str, landed: str | None, note: str | None) -> None:
    """What a decision you settled teaches memory (ADR 0065 §5, loam.contact_memory), inside its write: a moment added
    or made a contact; with your note, one ignored, a change dismissed, a pair not the same. Nothing else."""
    from loam import contact_memory  # it reads memory's switches: imported here, not at the top
    ref, at = f"contact-review:{row['id']}", lambda i: conn.execute(f"{SELECT} WHERE c.id = ?", (live(conn, i),)).fetchone() if i else None
    if row["kind"] == "match":
        moment, ids = json.loads(row["moment_json"]), json.loads(row["candidates_json"])
        others = [c for c in (at(i) for i in ids) if c is not None and c["id"] != landed]
        if outcome == "added":
            contact_memory.keep(conn, ref, [landed, *ids], contact_memory.added(moment, at(landed)))
        elif outcome == "created":
            contact_memory.keep(conn, ref, [landed, *ids], contact_memory.created(moment, others))
        elif outcome == "ignored" and note:
            contact_memory.keep(conn, ref, ids, contact_memory.ignored(moment, note))
    elif row["kind"] == "change" and outcome == "dismissed" and note and (contact := at(row["subject_id"])) is not None:
        fields = [FIELD_WORDS[f] for f in FIELDS if f in json.loads(row["changes_json"])]
        contact_memory.keep(conn, ref, [contact["id"]], contact_memory.dismissed(contact["name"], fields, note))
    elif row["kind"] == "merge" and outcome == "dismissed" and note:
        pair = [at(row["subject_id"]), at(row["other_id"])]
        if all(pair):
            contact_memory.keep(conn, ref, [row["subject_id"], row["other_id"]], contact_memory.not_same(pair[0]["name"], pair[1]["name"], note))


FIELD_WORDS = {"name": "name", "email": "email", "phone": "phone", "company": "company", "role": "role", "context_md": "context", "tags": "tags"}


# Held changes (ADR 0065): an agent's overwrites and removals wait for you; what only adds applies at once.

FIELDS = ("name", "email", "phone", "company", "role", "context_md", "tags")  # a change's fields, in the order they show


def _now(conn: sqlite3.Connection, contact: sqlite3.Row) -> dict:
    """A contact's fields as a change sees them: its details, context, and tags as loam spells them."""
    return {f: contact[f] for f in FIELDS[:-1]} | {"tags": tags_of(conn, [contact["id"]])[contact["id"]]}


def _same(field: str, a, b) -> bool:
    """Whether a field holds the same: tags by their keys, in any order; anything else as it is."""
    if field == "tags":
        return {tags.key(tags.clean(t)) for t in a or []} == {tags.key(tags.clean(t)) for t in b or []}
    return a == b


def _adds(field: str, before, after) -> bool:
    """Whether changing `before` to `after` only adds: a detail that was empty; the context with text added at its end,
    after a blank (a space or a new line), its own trailing blanks aside, so "EUR 100" never becomes "EUR 1000" nor an
    address a longer one, and no combining mark changes its last letter; tags keeping every one there was. An email in
    another case is the same address, in ASCII only: casefold() takes the Kelvin sign for a K and ß for ss."""
    if field == "tags":
        return {tags.key(tags.clean(t)) for t in before} <= {tags.key(tags.clean(t)) for t in after}
    if field == "context_md":
        kept = before.rstrip()
        return not kept or after == kept or (after.startswith(kept) and after[len(kept)].isspace())
    if field == "email" and before and after and before.isascii() and after.isascii() and before.strip().lower() == after.strip().lower():
        return True
    return not before


def _judge(conn: sqlite3.Connection, contact: sqlite3.Row, changes: dict, hold_all: bool) -> tuple[dict, dict]:
    """(what applies now, what waits as {field: [before, after]}): a field that would stay the same is neither."""
    now, applies, waits = _now(conn, contact), {}, {}
    for field in FIELDS:
        if field not in changes or _same(field, now[field], changes[field]):
            continue
        if not hold_all and _adds(field, now[field], changes[field]):
            applies[field] = changes[field]
        else:
            waits[field] = [now[field], [tags.clean(t) for t in changes[field]] if field == "tags" else changes[field]]
    return applies, waits


def hold(conn: sqlite3.Connection, contact_id: str, changes: dict, principal: int, hold_all: bool = False,
         run_id: int | None = None) -> tuple[dict, sqlite3.Row | None]:
    """An agent's change, inside a write: what only adds is written now, in its name; every overwrite or removal (all
    of it, with `hold_all`) waits as one `change` decision. The same change while one waits is that one; the same you
    dismissed in the last SETTLED_FOR is 409 dismissed, and past REVIEWS_MAX it's 429: then nothing is written at all,
    since the call is one decision. Returns (what was written, the decision or None)."""
    contact = _get(conn, contact_id)
    applies, waits = _judge(conn, contact, changes, hold_all)
    review = None
    if waits:
        said = json.dumps(waits, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        mine = "kind = 'change' AND author_id = ? AND subject_id = ? AND changes_json = ?"
        review = conn.execute(f"SELECT * FROM contact_review WHERE {mine} AND outcome IS NULL", (principal, contact_id, said)).fetchone()
        if review is None:
            since = (datetime.now(UTC) - SETTLED_FOR).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            if (gone := conn.execute(f"SELECT settled_at FROM contact_review WHERE {mine} AND outcome = 'dismissed' AND settled_at >= ?",
                                     (principal, contact_id, said, since)).fetchone()) is not None:
                raise ApiError(409, "dismissed", f"Your owner dismissed this same change on {gone[0][:10]}: nothing was written. Don't send it"
                                                 " again; send only what adds, if anything.")
            _room(conn, principal, "send only what adds (a detail that's empty, text at the end of the context, a tag), or wait"
                                   " until they've settled some")
            review = _review(conn, conn.execute("INSERT INTO contact_review (kind, author_id, run_id, subject_id, changes_json, created_at)"
                                                " VALUES ('change', ?, ?, ?, ?, ?)", (principal, run_id, contact_id, said, goals.now_iso())).lastrowid)
    if applies:
        update(conn, contact_id, applies, principal)
    return applies, review


def _apply(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """A held change written, in the asking agent's name, inside a write: only while every field still holds its
    `before` (the contact as the agent saw it, and as you saw it in your Inbox); else nothing, and False."""
    contact = conn.execute(f"{SELECT} WHERE c.id = ?", (row["subject_id"],)).fetchone()
    changes = json.loads(row["changes_json"])
    if contact is None or not all(_same(f, _now(conn, contact)[f], before) for f, (before, _) in changes.items()):
        return False
    update(conn, contact["id"], {f: after for f, (_, after) in changes.items()}, row["author_id"])
    return True


def review_json(conn: sqlite3.Connection, row: sqlite3.Row, names: dict[int, str]) -> dict:
    """A decision. A moment: its source's link, and its candidates still there (a deleted one drops out, a merged one is
    the contact kept, once). A held change: its contact (the one kept, if merged; null once deleted), each field before,
    after and `now`, and `stale` when one no longer holds its before. A suggested merge: its pair and why (PR 5 shows
    it in your Inbox; listed here so one never breaks the list)."""
    if row["kind"] == "merge":
        pair = [conn.execute(f"{SELECT} WHERE c.id = ?", (live(conn, i),)).fetchone() for i in (row["subject_id"], row["other_id"])]
        return {k: row[k] for k in ("id", "kind", "author_id", "created_at", "subject_id", "other_id", "rule", "reason", "outcome",
                                    "contact_id", "note", "settled_at")} | {
            "author": names[row["author_id"]] if row["author_id"] is not None else "loam",
            "contacts": [{k: c[k] for k in ("id", "name", "email", "company", "role", "last_contact", "created_by_id")}
                         | {"created_by": names[c["created_by_id"]]} if c is not None else None for c in pair]}  # an agent's look-alike shows
    if row["kind"] == "change":
        contact = conn.execute(f"{SELECT} WHERE c.id = ?", (live(conn, row["subject_id"]),)).fetchone()  # merged since: the one kept
        now = _now(conn, contact) if contact is not None else {}
        changes = json.loads(row["changes_json"])
        shown = [{"field": f, "before": changes[f][0], "after": changes[f][1], "now": now.get(f)} for f in FIELDS if f in changes]
        since = [c["field"] for c in shown if row["outcome"] is None and contact is not None and not _same(c["field"], c["now"], c["before"])]
        return {k: row[k] for k in ("id", "kind", "author_id", "created_at", "outcome", "subject_id", "note", "settled_at")} | {
            "author": names[row["author_id"]], "contact": {"id": contact["id"], "name": contact["name"]} if contact is not None else None,
            "changes": shown, "changed_since": since, "stale": row["outcome"] is None and (contact is None or bool(since))}
    moment = json.loads(row["moment_json"])
    source = json.loads(moment["source"])
    ids = [i for i in dict.fromkeys(live(conn, c) for c in json.loads(row["candidates_json"])) if i]  # merged since: the one kept, once
    found = {r["id"]: r for r in conn.execute(f"{SELECT} WHERE c.id IN ({','.join('?' * len(ids))})", ids)}
    tag_names = tags_of(conn, list(found))
    return {k: row[k] for k in ("id", "kind", "author_id", "created_at", "outcome", "contact_id", "note", "settled_at")} | {
        "author": names[row["author_id"]], "name": moment["name"], "email": moment.get("email"), "company": moment.get("company"),
        "text": moment["text"], "day": moment["day"], "tag": moment["tag"], "source": source, "link": link_of(conn, source),
        "candidates": [to_json(found[i], tag_names[i], names) for i in ids if i in found]}


# --- HTTP ------------------------------------------------------------------------------------


def require_contacts(request: Request, conn: Annotated[sqlite3.Connection, Depends(get_db)]) -> None:
    """Contacts are their own permission: you have it, an agent only if you ticked it (on top of read or write). An
    agent writes them only at or below their level (agents.check_own_write, ADR 0066)."""
    if "contacts" in getattr(request.state, "dormant_scopes", frozenset()):  # held, but above its clearance (ADR 0066)
        from loam import tokens  # loam.tokens' gate reaches this module's routes
        tokens.check_clearance(request, "contacts")
    if "contacts" not in getattr(request.state, "scopes", frozenset()):
        raise ApiError(403, "scope", "This token can't see contacts")
    agents.check_own_write(conn, request, "contacts")


router = APIRouter(dependencies=[Depends(require_contacts)])  # both mounts
owner_router = APIRouter()  # /ui/api only: deleting a contact, and listing and settling decisions, are yours alone
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Principal = Annotated[int, Depends(get_principal)]
Today = Annotated[date, Depends(get_today)]  # in loam's timezone
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(_printable)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200), AfterValidator(_printable)]
Email = Annotated[str, StringConstraints(strip_whitespace=True, max_length=320, pattern=r"^$|^[^@\s]+@[^@\s]+$")]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50, pattern=r"^[0-9+()./\- ]*$")]
CONTEXT_BYTES = 30_000  # a contact's context at most, as UTF-8: with its details and tags, one fits an agent's answer
CONTEXT_CHARS = 20_000
Context = Annotated[str, StringConstraints(max_length=CONTEXT_CHARS), utf8_max(CONTEXT_BYTES)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
TagList = Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=50)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContactIn(_Body):
    id: goals.GoalId | None = None  # a ULID: retrying the same create makes one contact
    name: Name
    email: Email | None = None
    phone: Phone | None = None
    company: Detail | None = None
    role: Detail | None = None
    context_md: Context = ""
    tags: TagList = []


class ContactPatch(_Body):
    name: Name | None = None
    email: Email | None = None  # "" or null clears it, as for the other details
    phone: Phone | None = None
    company: Detail | None = None
    role: Detail | None = None
    context_md: Context | None = None
    tags: TagList | None = None  # the full list
    ask_owner: bool = False  # an agent's: hold all of it for your owner, what adds too


class EntryIn(_Body):
    id: goals.GoalId | None = None
    day: date | None = None  # default: today
    text: Text


class EntryPatch(_Body):
    day: date | None = None
    text: Text | None = None


def _note_path(path: str) -> str:
    """A note's path in its vault, as get_note names it: its folders and a name ending in .md; no empty, . or .. part."""
    if not path.endswith(".md") or any(p.strip(".") == "" for p in path.split("/")):
        raise ValueError("must be a note's path in its vault, with its folders and .md")
    return _printable(path)


def _named(name: str) -> str:
    if not fold(name):
        raise ValueError("must have a letter or a digit")
    return name


# Where a moment was read: a pointer for you to open from the contact's page. Its shape is checked, not its target.
class NoteSource(_Body):
    kind: Literal["note"]
    vault_id: int = Field(ge=1)
    path: Annotated[str, StringConstraints(min_length=4, max_length=1024), AfterValidator(_note_path)]
    sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]  # the note's etag as read: the version that said it


class MeetingSource(_Body):
    kind: Literal["meeting"]
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]  # its Granola id, the meeting note's granola_id


class MessageSource(_Body):
    kind: Literal["message"]
    id: int = Field(ge=1)  # as read_messages gives it


class GoalSource(_Body):
    kind: Literal["goal"]
    id: Annotated[str, StringConstraints(pattern=r"^[0-9A-HJKMNP-TV-Z]{26}$|^recurrence:[0-9A-HJKMNP-TV-Z]{26}:\d{4}-\d{2}-\d{2}$")]


class MomentIn(_Body):
    name: Annotated[Name, AfterValidator(_named)]
    email: Email | None = None
    company: Detail | None = None
    text: Text
    day: date | None = None  # default: today
    tag: Literal["work", "personal"]
    source: Annotated[NoteSource | MeetingSource | MessageSource | GoalSource, Field(discriminator="kind")]
    contact_id: goals.GoalId | None = None  # the contact, by id: no matching
    ask_owner: bool = True  # could be more than one contact: leave it to your owner (202); false: a plain 409, to pick yourself


NOTE_MAX = 300  # your note on a decision you ignore or dismiss: one line


class Settle(_Body):
    action: Literal["add", "create", "ignore", "apply", "dismiss"]  # a moment's first three; a held change's last two
    contact_id: goals.GoalId | None = None  # with add: the candidate it lands on
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NOTE_MAX), AfterValidator(_printable)] | None = None


def _details(given: dict) -> dict:
    """Empty details are no details: stored as NULL. Name, context and tags can't be null."""
    for required in ("name", "context_md", "tags"):
        if required in given and given[required] is None:
            raise Invalid(f"{required} cannot be null")
    return {k: (v or None) if k in ("email", "phone", "company", "role") else v for k, v in given.items()}


def _out(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return to_json(row, tags_of(conn, [row["id"]])[row["id"]], agents.names(conn))


@router.get("/contacts")
def get_contacts(conn: Conn, request: Request, q: Annotated[str | None, Query(max_length=200)] = None, tag: Annotated[list[str], Query()] = [],
                 limit: Annotated[int, Query(ge=1, le=LIST_MAX)] = 200, offset: Annotated[int, Query(ge=0)] = 0):
    """At most `limit`; to an agent, as many as fit the answer budget from `offset`, `next_offset` reading on."""
    rows = list_contacts(conn, q, tag, offset + limit + 1)  # one more than the page: whether there's a next one
    tag_names, names = tags_of(conn, [r["id"] for r in rows]), agents.names(conn)
    return fill(rows, offset, limit, lambda page, after: {"contacts": [to_json(r, tag_names[r["id"]], names) for r in page],
                                                          "next_offset": after}, budget(request))


@router.post("/contacts", status_code=201)
def post_contact(conn: Conn, principal: Principal, body: ContactIn, response: Response, request: Request):
    with db.write(conn):
        row, created = create(conn, _details(body.model_dump()), principal)
        if created:
            run_changes.record(conn, request, "contact", row["id"], "created")
    response.status_code = 201 if created else 200
    return _out(conn, row)


@router.get("/contacts/{contact_id}")
def get_contact(conn: Conn, contact_id: str):
    """By an id merged away, the contact kept, with its own id: that tells an agent it was merged."""
    return _out(conn, _get(conn, resolve(conn, contact_id)))


HELD = ("Your owner decides on these in their Inbox; you aren't told. The rest is written. Don't send them again: the same"
        " change while it waits is the same one, and one they dismissed is refused for 30 days.")


@router.patch("/contacts/{contact_id}")
def patch_contact(conn: Conn, principal: Principal, contact_id: str, body: ContactPatch, request: Request, response: Response):
    """200 with the contact. An agent's overwrites and removals wait for your owner (ADR 0065): 202 with the contact as it
    is now (what only adds, written) and `held`; nothing at all on 409 dismissed or 429."""
    changes = _details(body.model_dump(exclude_unset=True, exclude={"ask_owner"}))
    held = None
    with db.write(conn):
        contact_id = resolve(conn, contact_id)
        if principal == agents.OWNER_ID:
            update(conn, contact_id, changes, principal)
            written = True
        else:
            written, held = hold(conn, contact_id, changes, principal, body.ask_owner, getattr(request.state, "in_run", None))
        if written:  # nothing written, nothing for the run's log
            run_changes.record(conn, request, "contact", contact_id)
    out = _out(conn, _get(conn, contact_id))
    if held is None:
        return out
    response.status_code = 202
    return out | {"held": {"review_id": held["id"], "fields": [f for f in FIELDS if f in json.loads(held["changes_json"])], "message": HELD}}


@owner_router.delete("/contacts/{contact_id}", status_code=204)
def delete_contact(conn: Conn, contact_id: str):
    delete(conn, contact_id)
    return Response(status_code=204)


@router.get("/contacts/{contact_id}/history")
def get_history(conn: Conn, request: Request, principal: Principal, contact_id: str, limit: Annotated[int, Query(ge=1, le=LIST_MAX)] = LOG_PAGE,
                before: Annotated[str | None, Query(min_length=1, max_length=64)] = None):
    """The history, newest first: `limit` entries, those after entry `before` for the next page; to an agent, as many as
    fit the answer budget. `more`: there are entries after the last one here."""
    names, yours = agents.names(conn), principal == agents.OWNER_ID  # a link into your browser is for you alone, as search's
    rows = history(conn, resolve(conn, contact_id), limit + 1, before)  # one more than asked: whether there are more
    return fill(rows, 0, limit, lambda page, after: {"history": [entry_json(r, names, conn if yours else None) for r in page],
                                                     "more": after is not None}, budget(request))


@router.post("/contacts/{contact_id}/history", status_code=201)
def post_entry(conn: Conn, principal: Principal, today: Today, contact_id: str, body: EntryIn, response: Response, request: Request):
    with db.write(conn):
        row, created = add_entry(conn, resolve(conn, contact_id), body.day or today, body.text, principal, body.id)
        if created:
            run_changes.record(conn, request, "contact", row["contact_id"])
    response.status_code = 201 if created else 200
    return entry_json(row, agents.names(conn))


@router.patch("/history/{entry_id}")
def patch_entry(conn: Conn, principal: Principal, entry_id: str, body: EntryPatch, request: Request):
    changes = body.model_dump(exclude_unset=True)
    for required in ("day", "text"):
        if required in changes and changes[required] is None:
            raise Invalid(f"{required} cannot be null")
    with db.write(conn):
        row = edit_entry(conn, entry_id, changes, principal) if changes else _entry(conn, entry_id)
        if changes:
            run_changes.record(conn, request, "contact", row["contact_id"])
    return entry_json(row, agents.names(conn))


@router.delete("/history/{entry_id}", status_code=204)
def delete_entry(conn: Conn, principal: Principal, entry_id: str):
    remove_entry(conn, entry_id, principal)
    return Response(status_code=204)


def _keep_text(tasks: BackgroundTasks, request: Request, source: dict | None, added: bool) -> None:
    """A message an entry now links: its full text fetched and kept after the answer, never inside the write."""
    if added and source and source.get("kind") == "message":
        from loam import inbound
        tasks.add_task(inbound.keep_bodies, request.app.state.integrations, [source["id"]])


# A moment's candidates: who each is, as much as tells them apart, never their context or history (get_contact has
# them), and as many as fit an error (http.ERROR_MAX), with `candidates_total`: a runtime cuts a long error's middle.
CANDIDATE = ("id", "name", "email", "company", "role", "last_contact")


def _ambiguous(name: str, shown: list[dict], total: int) -> str:
    more = f" or {total - len(shown)} more (`candidates_total`; find them with list_contacts)" if total > len(shown) else ""
    return (f"“{name}” could be {' or '.join(c['name'] for c in shown)}{more}: nothing was written. Call again with the contact_id"
            " of the one it is, or leave out ask_owner to leave it to your owner.")


ASKED = ("Your owner decides in their Inbox; you aren't told. Don't create this contact or add this entry yourself: asking"
         " again with the same moment answers what they decided, once they have.")


FROM_BEFORE = ("That note is one of your owner's notes from before: it logs no contacts, so nothing was written. Don't log"
               " this moment another way.")


def _from_before(conn: sqlite3.Connection, principal: int, source: "NoteSource") -> bool:
    """Whether a moment's note is one from before for a job the caller runs (loam.ingest.from_before, #95): by the
    version it says it read, or the one at its path now, whatever it says. Old notes log no contacts."""
    from loam import ingest  # it reads much of loam: imported here, not at the top
    jobs = [r[0] for r in conn.execute("SELECT id FROM ingest_job WHERE agent_id = ?", (principal,))]
    if not jobs:
        return False
    old = ingest.from_before(conn, jobs)
    now = conn.execute("SELECT i.etag FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ? AND i.item_type = 'note'"
                       " AND i.remote_key = ?", (source.vault_id, source.path)).fetchone()
    return old(source.vault_id, source.sha) or (now is not None and old(source.vault_id, now[0]))


@router.post("/contacts/moments", status_code=201)
def post_moment(conn: Conn, principal: Principal, today: Today, body: MomentIn, response: Response, request: Request, tasks: BackgroundTasks):
    """201 with the entry added (to a contact found, or made now), 200 when it was there already or your owner settled
    this moment (`matched` "owner"), or, nothing written, when its note is one of your notes from before (`dropped`,
    #95); ambiguous, 202 and the decision that now waits for your owner, or with ask_owner false 409 with the candidates,
    nothing written either way; by contact_id while the same moment waits, 409 waiting."""
    if body.source.kind == "message" and principal != agents.OWNER_ID:  # linking keeps it, with its text: only one it may read
        from loam import inbound
        if not inbound.messages_shown(conn, [body.source.id], principal):
            raise Invalid("source.id: not a message you may read (read_messages gives the ones you may)")
    if body.source.kind == "note" and principal != agents.OWNER_ID and _from_before(conn, principal, body.source):
        response.status_code = 200
        return {"matched": None, "added": False, "tags_added": [], "dropped": FROM_BEFORE}  # nothing written, nothing asked
    moment = {k: v or None for k, v in body.model_dump(include={"email", "company"}).items()} | {
        "name": body.name, "text": body.text, "tag": body.tag, "day": (body.day or today).isoformat(),
        "source": json.dumps(body.source.model_dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))}
    with db.write(conn):
        done = log_moment(conn, moment, principal, body.contact_id, body.ask_owner, getattr(request.state, "in_run", None))
        if done.get("added"):
            run_changes.record(conn, request, "contact", done["contact"]["id"], "created" if done["matched"] == "created" else "changed")
    if "waiting" in done:
        raise ApiError(409, "waiting", "This moment waits for your owner's decision already: nothing was written. Asking again later"
                                       " answers what they decided.", extra={"review_id": done["waiting"]["id"]})
    if "review" in done:  # yours to decide: its candidates are yours to see (Needs you), never the agent's (ADR 0066)
        response.status_code = 202
        return {"review_id": done["review"]["id"], "message": ASKED}
    if "candidates" in done:  # the agent picks: it reads other contacts, so its run is at their level from here (ADR 0066)
        agents.taint(conn, getattr(request.state, "in_run", None), levels.rank(levels.own(conn)["contacts"]), "your contacts")
        found = [{k: r[k] for k in CANDIDATE} for r in done["candidates"]]
        return JSONResponse(fill(found, 0, len(found), lambda shown, _: {"error": {"code": "ambiguous", "message": _ambiguous(body.name, shown, len(found))},
                                                                         "candidates": list(shown), "candidates_total": len(found)}, ERROR_MAX),
                            status_code=409)
    response.status_code = 201 if done["added"] else 200
    _keep_text(tasks, request, body.source.model_dump(), done["added"])
    # Placed by loam: what happened, never the contact it landed on, so a moment reads no contact (ADR 0066).
    return {"matched": done["matched"], "added": done["added"], "tags_added": done["tags_added"]} | (
        {"ignored": done["ignored"]} if done["matched"] == "owner" else {})


@owner_router.get("/contact-reviews")
def get_reviews(conn: Conn, state: Literal["open", "settled"] = "open"):
    """Waiting, oldest first; or the latest you settled, newest first."""
    names = agents.names(conn)
    return {"reviews": [review_json(conn, r, names) for r in reviews(conn, state)]}


@owner_router.post("/contact-reviews/{review_id}")
def post_review(conn: Conn, review_id: int, body: Settle, request: Request, tasks: BackgroundTasks):
    if body.action == "add" and body.contact_id is None:
        raise Invalid("contact_id: the candidate to add it to")
    row = settle(conn, review_id, body.action, body.contact_id, body.note)
    if row["kind"] == "match":
        _keep_text(tasks, request, json.loads(json.loads(row["moment_json"])["source"]), body.action in ("add", "create"))
    return review_json(conn, row, agents.names(conn))
