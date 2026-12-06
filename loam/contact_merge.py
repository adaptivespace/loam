"""Merging two contacts, and undoing a merge (ADR 0065): yours alone, from the UI (`/ui/api`; no `/api/v1` route
and no MCP tool), online only (never from the app's outbox: a merge is of the two contacts as you saw them). What may
come to you as a merge to decide: loam's own duplicate check (`check`, on every write that changes a contact's name,
email or company, and once over them all) and an agent's suggestion (`suggest`, the one `/api/v1` route here), each a
`merge` decision in your Inbox; a pair you said isn't the same, or whose merge you undid, never again.

`merge` makes two contacts one, in one write: the details you chose from either side, the context as you left it,
both sides' tags, and the other's history; the other's id becomes an alias of the one kept (loam.contacts' `resolve`),
so every link and memory naming it still finds the person. Each merge is kept for good by ids (`contact_merge`), with
both contacts as they were for UNDO_FOR, so `undo` can put them back without throwing away what changed since.
"""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from loam import agents, contact_memory, contacts, db, goals, tags
from loam.errors import Invalid, NotFound
from loam.http import ApiError, get_db, get_principal

router = APIRouter()  # /ui/api only: app.py mounts it there, yours alone
agent_router = APIRouter(dependencies=[Depends(contacts.require_contacts)])  # /api/v1 only: an agent's suggestion
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


MERGED = ("name", "email", "phone", "company", "role")  # the details a merge takes from one side or the other
UNDO_FOR = timedelta(days=30)  # how long a merge keeps both contacts as they were (its snapshot), for an undo


class Changed(Exception):
    """A merge refused: a contact changed since the merge view showed it (412)."""

    def __init__(self, ids: list[str]):
        self.ids = ids


def _exact(conn: sqlite3.Connection, contact_id: str) -> sqlite3.Row:
    """A contact by its own id, never through an alias: you merge only what you see. 404 merged, gone or not found."""
    row = conn.execute(f"{contacts.SELECT} WHERE c.id = ?", (contact_id,)).fetchone()
    if row is not None:
        return row
    if (kept := contacts.merged_into(conn, contact_id)) is not None:
        raise ApiError(404, "merged", f"This contact was merged into {kept} already: nothing was merged.")
    if conn.execute("SELECT 1 FROM contact_alias WHERE id = ?", (contact_id,)).fetchone():
        raise ApiError(404, "gone", contacts.GONE)
    raise NotFound(f"Contact {contact_id} not found")


def _pair(conn: sqlite3.Connection, contact_id: str, other_id: str) -> tuple[sqlite3.Row, sqlite3.Row]:
    if contact_id == other_id:
        raise ApiError(422, "same_contact", "A contact can't be merged with itself")
    return _exact(conn, contact_id), _exact(conn, other_id)


def _newer(a: sqlite3.Row, b: sqlite3.Row) -> tuple[sqlite3.Row, sqlite3.Row]:
    """(the one changed most recently, the other): contacts keep one modified_at, not one per field."""
    newer, older = sorted((a, b), key=lambda r: (r["modified_at"], r["id"]), reverse=True)
    return newer, older


def defaults(a: sqlite3.Row, b: sqlite3.Row) -> dict:
    """Per detail, the id of the contact whose value the kept one takes by default: the one changed most recently,
    unless its value is empty and the other's isn't."""
    newer, older = _newer(a, b)
    return {f: (newer if newer[f] or not older[f] else older)["id"] for f in MERGED}


def joined(a: sqlite3.Row, b: sqlite3.Row) -> str:
    """Both contexts, the one changed most recently first, a blank line between; an empty one, or one the same as the
    other, left out (the other then as it is). Only blank lines are trimmed where they meet: an indented first line
    (Markdown's code) or a line's trailing spaces (a break) stay."""
    texts = [r["context_md"] for r in _newer(a, b) if r["context_md"].strip()]
    if len(texts) == 2 and texts[0].strip() == texts[1].strip():
        texts = texts[:1]
    return texts[0].rstrip("\n") + "\n\n" + texts[1].strip("\n") if len(texts) == 2 else (texts[0] if texts else "")


def _too_long(text: str) -> bool:
    return len(text) > contacts.CONTEXT_CHARS or len(text.encode()) > contacts.CONTEXT_BYTES


def _open_naming(conn: sqlite3.Connection, ids: set[str]) -> list[sqlite3.Row]:
    """The decisions waiting for you that name any of these contacts: a change of one, a merge suggested with one, or a
    match with one among its candidates."""
    rows = conn.execute("SELECT * FROM contact_review WHERE outcome IS NULL ORDER BY id").fetchall()
    return [r for r in rows if {r["subject_id"], r["other_id"]} & ids or set(json.loads(r["candidates_json"] or "[]")) & ids]


def preview(conn: sqlite3.Connection, contact_id: str, other_id: str) -> dict:
    """What the merge view shows: both contacts, which stays by default (the older, whose id sits in the most links),
    each detail's default side, the joined context and whether it's too long, and the decisions waiting that name either."""
    a, b = _pair(conn, contact_id, other_id)
    context = joined(a, b)
    return {"contacts": [a, b], "keep": min((a, b), key=lambda r: (r["created_at"], r["id"]))["id"], "fields": defaults(a, b),
            "context_md": context, "too_long": _too_long(context),
            "decisions": [{"id": r["id"], "kind": r["kind"]} for r in _open_naming(conn, {a["id"], b["id"]})]}


def _lost(kept_value: str | None, lost_value: str | None, same) -> str | None:
    """The value the kept contact didn't take, for its alias: none where it was empty or the same as the kept one's. One
    you chose against for an empty value is kept too, for matching only, so a moment by it still finds the person."""
    return None if not lost_value or (kept_value and same(kept_value, lost_value)) else lost_value


def merge(conn: sqlite3.Connection, contact_id: str, other_id: str, keep: str, fields: dict, context_md: str, seen: dict,
          review_id: int | None = None) -> int:
    """Yours: the two contacts become `keep`, in one write. It takes each detail from the side `fields` names (a contact
    id per detail), `context_md` as you left it, and both sides' tags; the other's history moves onto it, and the other
    is deleted, its id an alias of the kept one with the name and email the kept one didn't take, so `match` still finds
    it by them. Aliases of the other point at the kept one (one hop). Decisions waiting: a change of the other, or a
    merge suggested of it with a third, settle `stale`; this pair's own suggestion `merged`; a match's candidates name
    the kept one instead. Only what you saw: `seen` is both contacts' modified_at as the view showed them (412 Changed
    otherwise), and neither may be an alias (404). Returns the merge's id (`contact_merge`, kept for good, by ids)."""
    with db.write(conn):
        a, b = _pair(conn, contact_id, other_id)
        pair = {a["id"]: a, b["id"]: b}
        if keep not in pair:
            raise Invalid("keep: one of the two contacts")
        if set(fields) != set(MERGED) or not set(fields.values()) <= set(pair):
            raise Invalid("fields: name, email, phone, company and role, each the id of the contact whose value it takes")
        if set(seen) != set(pair):
            raise Invalid("seen: both contacts' modified_at, by their ids")
        if _too_long(context_md):
            raise ApiError(422, "too_long", f"The context is longer than a contact's may be ({contacts.CONTEXT_BYTES:,} bytes): shorten it.")
        low, high = sorted(pair)
        if review_id is not None and conn.execute("SELECT 1 FROM contact_review WHERE id = ? AND kind = 'merge' AND outcome IS NULL"
                                                  " AND subject_id = ? AND other_id = ?", (review_id, low, high)).fetchone() is None:
            raise Invalid("review_id: not a suggestion waiting to merge these two")
        if any(seen[i] != pair[i]["modified_at"] for i in pair):
            raise Changed(list(pair))
        gone = high if keep == low else low
        now = goals.now_iso()
        snapshot = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM contact WHERE id IN (?, ?)", (keep, gone))}
        for i, names in contacts.tags_of(conn, list(pair)).items():
            snapshot[i]["tags"] = names
        snapshot["written"] = {"context_md": context_md}  # an edited context can't be told from both sides: undo compares with it
        values = {f: pair[fields[f]][f] for f in MERGED}
        other_side = {f: pair[gone if fields[f] == keep else keep][f] for f in MERGED}

        entries = [r[0] for r in conn.execute("SELECT id FROM contact_entry WHERE contact_id = ? ORDER BY id", (gone,))]
        conn.execute("UPDATE contact_entry SET contact_id = ? WHERE contact_id = ?", (keep, gone))  # search's trigger re-indexes both
        added = [r[0] for r in conn.execute("SELECT tag_id FROM contact_tag WHERE contact_id = ? AND tag_id NOT IN"
                                            " (SELECT tag_id FROM contact_tag WHERE contact_id = ?) ORDER BY tag_id", (gone, keep))]
        conn.executemany("INSERT INTO contact_tag (contact_id, tag_id) VALUES (?, ?)", [(keep, t) for t in added])
        conn.execute("UPDATE contact SET name = ?, email = ?, phone = ?, company = ?, role = ?, context_md = ?, modified_at = ?,"
                     " modified_by_id = ? WHERE id = ?", (*values.values(), context_md, now, agents.OWNER_ID, keep))

        waiting = _open_naming(conn, {gone})
        merged = [r["id"] for r in waiting if r["kind"] == "merge" and (r["subject_id"], r["other_id"]) == (low, high)]
        stale = [r["id"] for r in waiting if r["kind"] in ("change", "merge") and r["id"] not in merged]
        candidates = {r["id"]: json.loads(r["candidates_json"]) for r in waiting if r["kind"] == "match"}
        conn.executemany("UPDATE contact_review SET outcome = 'stale', settled_at = ? WHERE id = ?", [(now, i) for i in stale])
        conn.executemany("UPDATE contact_review SET outcome = 'merged', contact_id = ?, settled_at = ? WHERE id = ?", [(keep, now, i) for i in merged])
        for i, before in candidates.items():
            conn.execute("UPDATE contact_review SET candidates_json = ? WHERE id = ?",
                         (json.dumps(list(dict.fromkeys(keep if c == gone else c for c in before))), i))

        # Before the other goes: the foreign key would null these aliases' contact_id with it, and nothing would tell
        # which were its. Re-pointed now, they name the kept one, so an alias never points at another.
        aliases = [r[0] for r in conn.execute("SELECT id FROM contact_alias WHERE contact_id = ? ORDER BY id", (gone,))]
        conn.execute("UPDATE contact_alias SET contact_id = ? WHERE contact_id = ?", (keep, gone))

        merge_id = conn.execute(
            "INSERT INTO contact_merge (kept_id, removed_id, review_id, merged_at, fields_json, moved_json, snapshot_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (keep, gone, review_id, now, json.dumps({f: fields[f] for f in MERGED} | {"context_md": "joined" if context_md == joined(a, b) else "edited"}),
             json.dumps({"entries": entries, "tags": added, "stale": stale, "merged": merged, "candidates": candidates, "aliases": aliases}),
             json.dumps(snapshot, ensure_ascii=False))).lastrowid
        # What it teaches memory (ADR 0065 §5): the names as they were, the kept contact's company after.
        contact_memory.keep(conn, f"contact-merge:{merge_id}", [keep, gone],
                            contact_memory.merged(pair[gone]["name"], pair[keep]["name"], values["company"]))
        conn.execute("DELETE FROM contact WHERE id = ?", (gone,))  # its contact_tag rows cascade; its entries moved
        conn.execute("INSERT INTO contact_alias (id, contact_id, name, email, merge_id) VALUES (?, ?, ?, ?, ?)",
                     (gone, keep, _lost(values["name"], other_side["name"], lambda x, y: contacts.fold(x) == contacts.fold(y)),
                      _lost(values["email"], other_side["email"], lambda x, y: x.strip().casefold() == y.strip().casefold()), merge_id))
        tags.drop_unused(conn)
        check(conn, [keep])  # its name, email or company may be new: against its groups
    return merge_id


def purge(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    """Merges' snapshots past UNDO_FOR, with the daily purge: both contacts as they were go, the audit by ids stays."""
    with db.write(conn):
        conn.execute("UPDATE contact_merge SET snapshot_json = NULL WHERE snapshot_json IS NOT NULL AND merged_at < ?",
                     (_iso((now or datetime.now(UTC)) - UNDO_FOR),))


# --- undo, within UNDO_FOR (ADR 0065) ----------------------------------------------------------------------------

LABELS = {"name": "name", "email": "email", "phone": "phone", "company": "company", "role": "role", "context_md": "context"}


def _answer(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """An undo as it's answered, every time it's asked: what it left as it was (undo_json, ids and counts only, kept for
    good), in words with the contacts' names as they are now."""
    undo = json.loads(row["undo_json"])
    names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM contact WHERE id IN (?, ?)", (row["kept_id"], row["removed_id"]))}
    kept, back = names.get(row["kept_id"], "the contact kept"), names.get(row["removed_id"], "The contact merged")
    said = [f"{back} is back on its own."]
    if fields := [LABELS[f] for f in undo["fields_kept"]]:
        said.append(f"Kept {kept}'s {' and '.join(fields)}: you changed {'it' if len(fields) == 1 else 'them'} since.")
    if n := undo["entries_added_since"]:
        said.append(f"{n} {'entry' if n == 1 else 'entries'} added since {'stays' if n == 1 else 'stay'} on {kept}.")
    if n := undo["entries_deleted_since"]:
        said.append(f"{n} moved {'entry was' if n == 1 else 'entries were'} deleted since.")
    return {"merge_id": row["id"], "undone_at": row["undone_at"], "kept_id": row["kept_id"], "restored_id": row["removed_id"]} | undo | {
        "message": " ".join(said)}


NEWER = "A later merge touches one of these contacts: undo that one first."


def _later_merge(conn: sqlite3.Connection, row: sqlite3.Row) -> bool:
    """Whether a later merge, not undone, touches either contact: then this one can't be undone yet (aliases one hop)."""
    return conn.execute("SELECT 1 FROM contact_merge WHERE id > ? AND undone_at IS NULL AND (kept_id IN (?, ?) OR removed_id IN (?, ?))",
                        (row["id"], row["kept_id"], row["removed_id"], row["kept_id"], row["removed_id"])).fetchone() is not None


def merges_on(conn: sqlite3.Connection, contact_id: str, now: datetime | None = None) -> list[dict]:
    """The merges into this contact that may still be undone, newest first, for its page ("Merged from Sam Lee"): each
    with the merged contact's name as it was (from the snapshot, so only within UNDO_FOR), and `refused`, why Undo
    can't be now (a later merge), else None."""
    rows = conn.execute("SELECT * FROM contact_merge WHERE kept_id = ? AND undone_at IS NULL AND snapshot_json IS NOT NULL AND merged_at >= ?"
                        " ORDER BY id DESC", (contact_id, _iso((now or datetime.now(UTC)) - UNDO_FOR))).fetchall()
    return [{"id": r["id"], "merged_at": r["merged_at"], "removed_id": r["removed_id"],
             "name": json.loads(r["snapshot_json"])[r["removed_id"]]["name"], "refused": NEWER if _later_merge(conn, r) else None} for r in rows]


def undo(conn: sqlite3.Connection, merge_id: int, now: datetime | None = None) -> dict:
    """Yours, in one write, within UNDO_FOR of the merge: the contact merged away is back under its own id (a restore of
    the same contact: its alias held the id), with its fields and tags as they were, the entries moved still on the kept
    one (as they are now), and the aliases the merge pointed at the kept one. The kept one gets back each value the merge
    wrote over, only while it still holds what the merge wrote (else it stays, named in the answer), and loses the tags
    the merge added. A match still waiting gets its candidates back; what the merge settled stays settled. Entries added
    to the kept one since stay there. Undone already: the same answer, nothing changed. Refused (409, nothing changed)
    unless it's the newest merge touching either contact not undone yet (so aliases stay one hop and no later merge's
    moves are pulled from under it), and its snapshot is still there (cleared after UNDO_FOR, or when either contact,
    or one merged into it, was deleted)."""
    with db.write(conn):
        row = conn.execute("SELECT * FROM contact_merge WHERE id = ?", (merge_id,)).fetchone()
        if row is None:
            raise NotFound(f"Merge {merge_id} not found")
        if row["undone_at"] is not None:
            return _answer(conn, row)
        kept, back = row["kept_id"], row["removed_id"]
        if _later_merge(conn, row):
            raise ApiError(409, "newer_merge", f"{NEWER} Nothing changed.")
        current = conn.execute("SELECT * FROM contact WHERE id = ?", (kept,)).fetchone()
        too_old = row["merged_at"] < _iso((now or datetime.now(UTC)) - UNDO_FOR)
        if row["snapshot_json"] is None or current is None or too_old:
            raise ApiError(409, "too_late", "This merge can't be undone any more: it's over 30 days old, or one of its contacts was"
                                            " deleted since. Nothing changed.")
        snapshot, fields, moved = json.loads(row["snapshot_json"]), json.loads(row["fields_json"]), json.loads(row["moved_json"])
        was_kept, was_back, written = snapshot[kept], snapshot[back], snapshot.get("written", {}).get("context_md")
        at = goals.now_iso()

        # Its alias goes before the contact comes back under the id: the trigger refuses an alias's id to a contact.
        conn.execute("DELETE FROM contact_alias WHERE id = ?", (back,))
        columns = [c for c in was_back if c != "tags"]
        conn.execute(f"INSERT INTO contact ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", [was_back[c] for c in columns])
        # staff-engineer: tags come back by their display names, as the snapshot keeps them: a tag renamed within
        # UNDO_FOR comes back under its old name (a new tag, if the new name is another key). Ids would need the
        # snapshot to outlive a tag's deletion; names are what you saw.
        contacts._set_tags(conn, back, was_back["tags"])
        # Only once it's there again: an alias's contact_id and an entry's must name a contact.
        conn.executemany("UPDATE contact_alias SET contact_id = ? WHERE id = ? AND contact_id = ?", [(back, a, kept) for a in moved["aliases"]])
        still = [r[0] for r in conn.execute("SELECT id FROM contact_entry WHERE contact_id = ? AND id IN (SELECT value FROM json_each(?))",
                                            (kept, json.dumps(moved["entries"])))]
        conn.executemany("UPDATE contact_entry SET contact_id = ? WHERE id = ?", [(back, e) for e in still])
        added_since = conn.execute("SELECT count(*) FROM contact_entry WHERE contact_id = ? AND created_at > ?", (kept, row["merged_at"])).fetchone()[0]

        # The kept one's values the merge wrote over, back where it still holds them.
        wrote = {f: was_back[f] for f in MERGED if fields[f] == back and was_back[f] != was_kept[f]}
        if written is not None and written != was_kept["context_md"]:
            wrote["context_md"] = written
        restore = {f: was_kept[f] for f, value in wrote.items() if current[f] == value}
        conn.execute(f"UPDATE contact SET {''.join(f'{f} = ?, ' for f in restore)}modified_at = ?, modified_by_id = ? WHERE id = ?",
                     (*restore.values(), at, agents.OWNER_ID, kept))
        conn.executemany("DELETE FROM contact_tag WHERE contact_id = ? AND tag_id = ?", [(kept, t) for t in moved["tags"]])
        # A match still waiting: only this merge's own re-pointing reversed, on its candidates as they are now, so another
        # merge's since (or its undo) stays as it left them. The kept one names the one back again where the merge made it
        # so; the one back returns where it was, when the kept one was a candidate too.
        for i, before in moved["candidates"].items():
            if (found := conn.execute("SELECT candidates_json FROM contact_review WHERE id = ? AND outcome IS NULL", (int(i),)).fetchone()) is None:
                continue
            now = [back if c == kept and kept not in before else c for c in json.loads(found[0])]
            if back in before and back not in now:
                now.insert(min(before.index(back), len(now)), back)
            conn.execute("UPDATE contact_review SET candidates_json = ? WHERE id = ?", (json.dumps(list(dict.fromkeys(now))), int(i)))
        tags.drop_unused(conn)

        undone = {"fields_kept": [f for f in LABELS if f in wrote and f not in restore], "entries_added_since": added_since,
                  "entries_deleted_since": len(moved["entries"]) - len(still)}
        conn.execute("UPDATE contact_merge SET undone_at = ?, undo_json = ?, snapshot_json = NULL WHERE id = ?", (at, json.dumps(undone), merge_id))
        check(conn, [back, kept])  # both against their groups, this pair never again (refused: undone)
        contact_memory.remove(conn, f"contact-merge:{merge_id}")  # what the merge taught memory goes with it
        return _answer(conn, conn.execute("SELECT * FROM contact_merge WHERE id = ?", (merge_id,)).fetchone())


# --- suggested merges: loam's duplicate check, and agents' suggestions (ADR 0065 §3 §4) -------------------

CHECK_MAX = 100  # loam's own suggestions waiting at once: past it, the check adds none until some are settled
NOT_SAME = ("Your owner said these two aren't the same person, or undid their merge: nothing was written. Don't suggest it"
            " again.")


def _waiting(conn: sqlite3.Connection, low: str, high: str) -> sqlite3.Row | None:
    """The suggestion of this pair waiting for you, whoever made it (one at most: the unique index)."""
    return conn.execute("SELECT * FROM contact_review WHERE kind = 'merge' AND outcome IS NULL AND subject_id = ? AND other_id = ?",
                        (low, high)).fetchone()


def _known_as(conn: sqlite3.Connection, contact_id: str) -> list[str]:
    """A contact's ids: its own, and those of the contacts merged into it (their aliases)."""
    return [contact_id, *(r[0] for r in conn.execute("SELECT id FROM contact_alias WHERE contact_id = ?", (contact_id,)))]


def refused(conn: sqlite3.Connection, a: str, b: str) -> bool:
    """Whether the pair is never suggested again: you said they aren't the same, or you undid their merge (on purpose).
    For good: also once either has had another merged into it, by any id each was known by (you said Ana isn't Bo, then
    merged Ana into Cleo: Cleo and Bo are still refused), in either order."""
    xs, ys = _known_as(conn, a), _known_as(conn, b)
    x, y = ",".join("?" * len(xs)), ",".join("?" * len(ys))
    either = f"((%s IN ({x}) AND %s IN ({y})) OR (%s IN ({y}) AND %s IN ({x})))"
    return conn.execute(f"SELECT 1 FROM contact_review WHERE kind = 'merge' AND outcome = 'dismissed' AND "
                        f"{either % ('subject_id', 'other_id', 'subject_id', 'other_id')}"
                        f" UNION ALL SELECT 1 FROM contact_merge WHERE undone_at IS NOT NULL AND "
                        f"{either % ('kept_id', 'removed_id', 'kept_id', 'removed_id')}",
                        [*xs, *ys, *ys, *xs] * 2).fetchone() is not None


def _company(company: str | None) -> str:
    """A company as the check groups it: its folded words, so "Example AG" and "example ag." are one."""
    return " ".join(contacts.fold(company or ""))


def duplicates(rows: list[sqlite3.Row], only: str | None = None) -> list[tuple[str, str, str]]:
    """The possible duplicates among `rows` (id, name, email, company), each (low id, high id, rule), the email pairs
    first: `email`, an address (filled, any case) exactly these two hold (three or more: a shared one, an office's);
    `name`, both at the same company (filled, folded) and names folded equal or `close` (match's own rule). Grouped by
    email and by company, so names are compared only within a company: linear in the contacts, plus each company's
    group. With `only`, the pairs that contact is in: its own keys first, then the rows that share them, its name compared
    (folded) only with those at its company."""
    if only is not None:
        return _pairs_of(rows, only)
    by_email: dict[str, list[sqlite3.Row]] = {}
    by_company: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        if email := (r["email"] or "").strip().casefold():
            by_email.setdefault(email, []).append(r)
        if company := _company(r["company"]):
            by_company.setdefault(company, []).append(r)
    found: dict[tuple[str, str], str] = {}
    for group in by_email.values():
        if len(group) == 2 and (only is None or only in (group[0]["id"], group[1]["id"])):
            found.setdefault(tuple(sorted(r["id"] for r in group)), "email")
    for group in by_company.values():
        if len(group) < 2:
            continue
        named = [(r["id"], contacts.fold(r["name"])) for r in group]
        for (x, fx), (y, fy) in combinations(named, 2):
            if fx == fy or contacts.close(fx, fy):
                found.setdefault(tuple(sorted((x, y))), "name")
    return [(low, high, rule) for (low, high), rule in sorted(found.items(), key=lambda p: p[1] != "email")]


def _pairs_of(rows: list[sqlite3.Row], only: str) -> list[tuple[str, str, str]]:
    """`duplicates` for one contact: its email held by exactly one other, then those at its company with a name equal or
    close. Every row's email and company are read; names are folded only at its company."""
    me = next((r for r in rows if r["id"] == only), None)
    if me is None:
        return []
    found: dict[tuple[str, str], str] = {}
    if email := (me["email"] or "").strip().casefold():
        same = [r["id"] for r in rows if (r["email"] or "").strip().casefold() == email]
        if len(same) == 2:
            found[tuple(sorted(same))] = "email"
    if company := _company(me["company"]):
        mine = contacts.fold(me["name"])
        for r in rows:
            if r["id"] != only and _company(r["company"]) == company and ((theirs := contacts.fold(r["name"])) == mine or contacts.close(mine, theirs)):
                found.setdefault(tuple(sorted((only, r["id"]))), "name")
    return [(low, high, rule) for (low, high), rule in found.items()]


def check(conn: sqlite3.Connection, contact_ids: list[str] | None = None) -> int:
    """loam's own suggestions, inside a write: the pairs `duplicates` finds for these contacts (None: every contact, the
    backfill), never one waiting already, refused for good, or past CHECK_MAX waiting. Returns how many it added.

    staff-engineer: one lean query of every contact (id, name, email, company), keyed in Python: linear in the contacts
    for every write that changes a name, email or company, inside its db.write (measured in review: 2.9 ms at 1,000
    contacts, 20 ms at 5,000, 71 ms at 20,000). Fine at a personal CRM's size. The upgrade path, past it: folded
    `email_key` and `company_key` columns on contact, indexed and kept in step by the same writes, so a contact's check
    reads its own groups alone."""
    rows = conn.execute("SELECT id, name, email, company FROM contact").fetchall()
    pairs = duplicates(rows) if contact_ids is None else [p for c in dict.fromkeys(contact_ids) for p in duplicates(rows, c)]
    room = CHECK_MAX - conn.execute("SELECT count(*) FROM contact_review WHERE kind = 'merge' AND author_id IS NULL AND outcome IS NULL").fetchone()[0]
    added = 0
    for low, high, rule in pairs:
        if added >= room:
            break
        if _waiting(conn, low, high) is None and not refused(conn, low, high):
            conn.execute("INSERT INTO contact_review (kind, subject_id, other_id, rule, created_at) VALUES ('merge', ?, ?, ?, ?)",
                         (low, high, rule, goals.now_iso()))
            added += 1
    return added


def backfill(conn: sqlite3.Connection) -> None:
    """The check over every contact, once (at start, while `instance.contacts_checked_at` is null), then the marker, in
    one write. A new install sets the marker with no contacts. After it, each write checks its own contact."""
    with db.write(conn):
        if conn.execute("SELECT contacts_checked_at FROM instance").fetchone()[0] is not None:
            return
        check(conn)
        conn.execute("UPDATE instance SET contacts_checked_at = ?", (goals.now_iso(),))


def suggest(conn: sqlite3.Connection, contact_id: str, other_id: str, reason: str, principal: int, run_id: int | None = None) -> sqlite3.Row:
    """An agent's suggestion that two contacts are one person, inside a write: both ids resolve through aliases. The same
    pair waiting is that one (whoever suggested it, loam's check too); a pair refused for good is 409 dismissed; past
    REVIEWS_MAX of the agent's waiting, of every kind, 429. Your Inbox shows it; the agent isn't told what you decide."""
    a, b = contacts.resolve(conn, contact_id), contacts.resolve(conn, other_id)
    if a == b:
        raise ApiError(422, "same_contact", "These are one contact already (an old id leads to the other): nothing to suggest.")
    low, high = sorted((a, b))
    if (row := _waiting(conn, low, high)) is not None:
        return row
    if refused(conn, low, high):
        raise ApiError(409, "dismissed", NOT_SAME)
    contacts._room(conn, principal, "wait until your owner has settled some")
    review_id = conn.execute("INSERT INTO contact_review (kind, author_id, run_id, subject_id, other_id, reason, created_at)"
                             " VALUES ('merge', ?, ?, ?, ?, ?, ?)", (principal, run_id, low, high, reason, goals.now_iso())).lastrowid
    return conn.execute("SELECT * FROM contact_review WHERE id = ?", (review_id,)).fetchone()


# --- HTTP -------------------------------------------------------------------------------------------------------


class MergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    other_id: goals.GoalId
    keep: goals.GoalId  # the id that stays: one of the two
    fields: dict[Literal["name", "email", "phone", "company", "role"], goals.GoalId]  # per detail, the contact whose value it takes
    context_md: Annotated[str, StringConstraints(max_length=4 * contacts.CONTEXT_BYTES)]  # as you left it; over a contact's: 422 too_long
    seen: dict[goals.GoalId, str]  # both contacts' modified_at, as the view showed them
    review_id: int | None = None  # the suggestion in your Inbox it came from


@router.get("/contacts/{contact_id}/merge")
def get_merge(conn: Conn, contact_id: str, other: Annotated[str, Query(min_length=1, max_length=64)]):
    """The merge view: both contacts, the defaults, and what else it touches."""
    shown = preview(conn, contact_id, other)
    return shown | {"contacts": [contacts._out(conn, r) for r in shown["contacts"]]}


@router.post("/contacts/{contact_id}/merge")
def post_merge(conn: Conn, contact_id: str, body: MergeIn):
    """Online only: never from the outbox (a merge is what you saw, then). 412 changed, with both as they are now."""
    try:
        merge_id = merge(conn, contact_id, body.other_id, body.keep, body.fields, body.context_md, body.seen, body.review_id)
    except Changed as changed:
        return JSONResponse({"error": {"code": "changed", "message": "A contact changed since you opened the merge: look again. Nothing was merged."},
                             "contacts": [contacts._out(conn, contacts._get(conn, i)) for i in changed.ids]}, status_code=412)
    return {"merge_id": merge_id, "contact": contacts._out(conn, contacts._get(conn, body.keep))}


@router.get("/contacts/{contact_id}/merges")
def get_merges(conn: Conn, contact_id: str):
    """What the contact's page lists as "Merged from …", with Undo while it can be."""
    return {"merges": merges_on(conn, contact_id)}


@router.post("/contact-merges/{merge_id}/undo")
def post_undo(conn: Conn, merge_id: int):
    """Online only, as the merge. 200 with what it left as it was; undone already, the same; 409 when it can't be."""
    return undo(conn, merge_id)


class SuggestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    other_id: goals.GoalId
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=contacts.NOTE_MAX), AfterValidator(contacts._printable)]


SUGGESTED = ("Your owner decides in their Inbox whether these are one person, and merges them if so; you aren't told. Don't"
             " suggest it again: the same pair while it waits is the same suggestion.")


@agent_router.post("/contacts/{contact_id}/merge-suggestions", status_code=202)
def post_suggestion(conn: Conn, principal: Annotated[int, Depends(get_principal)], contact_id: str, body: SuggestIn, request: Request):
    """202 with the suggestion that waits for your owner (the same pair waiting: that one); 409 dismissed for a pair
    refused for good; 422 same_contact; 429 past REVIEWS_MAX. Nothing an agent reads tells it what was decided."""
    with db.write(conn):
        row = suggest(conn, contact_id, body.other_id, body.reason, principal, getattr(request.state, "in_run", None))
    return {"review_id": row["id"], "message": SUGGESTED}
