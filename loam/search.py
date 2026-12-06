"""Systemwide search (ADR 0017 "One full-text index"): one query over goals and their comments, calendar events,
contacts, email messages, Reader articles and highlights, and your chats, in one SQLite FTS5 index. Plain functions plus
the route. A vault's notes join the answer last, matched apart (_note_hits): their text is in git, not in this index.

The index is `search_doc` (kind, ref, title, body) and its FTS5 table `search_fts`, kept current by triggers in the
transaction of every write (migrations 34 to 37, and 59). Each kind's document is a view, `search_<kind>`, which the
triggers, the migration's backfill and `rebuild` share, so a document is defined once. `rebuild` is the safety net: with
the daily purge and after `loam restore`, it re-derives every document and fixes only those that differ, in short writes.

A hit is shown only if it can be opened, by the same rule as its own route: a goal while it lives (a recurring one as
its current occurrence, once per series), a comment while its goal does, an event of a visible calendar of an enabled
integration, a contact, a message while loam keeps it (30 days), an article (in the library or Archive) and a
highlight while its document is there and the Reader integration is on and its source shown, a conversation and its
messages (yours alone: never an agent's). Each word typed is matched as a prefix, all of them required, in any
case and with or without accents; hits are ranked by bm25 (a word in the title counts more), then the most recently
changed first.
"""

import json
import re
import sqlite3
import unicodedata
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request

from loam import agents, db, goals, inbound, levels, notes, private_rules, reading, recurrence
from loam.errors import NotFound
from loam.integrations import store, vault
from loam.http import fill, get_db, get_today

AGENT_KINDS = ("goal", "comment", "event", "contact", "message", "article", "highlight")  # all an agent may ever search
# Yours alone (ADR 0020): your chats are never an agent's, whatever its scopes, or any agent could read your
# conversations with the others. `find` gives a reader other than you nothing outside AGENT_KINDS.
OWNER_KINDS = ("conversation", "chat_message")
KINDS = AGENT_KINDS + OWNER_KINDS  # the palette's order of groups
PER_KIND = 8
WORDS_MAX = 8  # words of a query used; the rest are ignored
TITLE_WEIGHT = 4.0  # bm25: a word in a title counts this many times one in a body
SNIPPET_WORDS = 16
SNIPPET_SCAN = 20_000  # words of a body looked through for a match; past them, its start is shown
_WORD = re.compile(r"\w+")
_BATCH = 50  # candidates per kind looked at in one go; more only while hits are hidden


def match_expression(q: str) -> str | None:
    """The FTS5 query for what someone typed: each word quoted (so nothing in it is syntax), a prefix from two letters
    on, all of them required. None when there's no word in it."""
    words = _WORD.findall(q)[:WORDS_MAX]
    return " ".join(f'"{w}"*' if len(w) > 1 else f'"{w}"' for w in words) or None


def _candidates(conn: sqlite3.Connection, match: str, kinds: tuple[str, ...], skip: int, take: int | None) -> list[sqlite3.Row]:
    """Matching documents of these kinds, best first: of each kind the `take` (None: all) after the first `skip`."""
    return conn.execute(
        "WITH hit AS (SELECT rowid AS id, bm25(search_fts, ?, 1.0) AS score FROM search_fts WHERE search_fts MATCH ?)"
        " SELECT id, kind, ref FROM (SELECT d.id, d.kind, d.ref, row_number() OVER (PARTITION BY d.kind ORDER BY h.score, d.id DESC) AS n"
        f" FROM hit h JOIN search_doc d ON d.id = h.id WHERE d.kind IN ({_marks(list(kinds))})) WHERE n > ? AND n <= ? ORDER BY kind, n",
        (TITLE_WEIGHT, match, *kinds, skip, skip + take if take is not None else 1 << 62)).fetchall()


def scores(conn: sqlite3.Connection, words: list[str], kind: str) -> dict[int | str, float]:
    """Each document of `kind` with any of `words` (each matched whole, any case and accents), by its ref: its bm25 score,
    lower the better. For the daily briefing's highlights that fit the day's newsletters (loam.briefing)."""
    match = " OR ".join(f'"{w}"' for w in words if _WORD.fullmatch(w))
    if not match:
        return {}
    return dict(conn.execute("SELECT d.ref, bm25(search_fts, ?, 1.0) FROM search_fts JOIN search_doc d ON d.id = search_fts.rowid"
                             " WHERE search_fts MATCH ? AND d.kind = ?", (TITLE_WEIGHT, match, kind)).fetchall())


def _fold(word: str) -> str:
    """A word as the index compares it: any case, without accents (unicode61, remove_diacritics 2)."""
    word = word.casefold()
    return word if word.isascii() else "".join(c for c in unicodedata.normalize("NFKD", word) if not unicodedata.combining(c))


def snippet(body: str, q: str) -> list[str]:
    """The body's first passage with a word of `q` in it (or, with none, its start), as segments: plain, matched, plain,
    …, always an odd count; none for an empty body. Whitespace is collapsed, and `…` stands for what's cut.

    staff-engineer: in Python, not FTS5's snippet(): that reads every instance of every word in the document, which with
    "th" typed took 1.4 s for eight long articles. This reads the words in order and stops at the first match
    (or after SNIPPET_SCAN words). It matches as the index does (prefix, case, accents), close enough to mark the words."""
    wanted = [_fold(w) for w in _WORD.findall(q)[:WORDS_MAX]]

    def found(word: str) -> bool:
        word = _fold(word)
        return any(word.startswith(w) if len(w) > 1 else word == w for w in wanted)

    before: deque[re.Match] = deque(maxlen=5)  # the match and the four words before it
    words: list[re.Match] = []
    for n, m in enumerate(_WORD.finditer(body)):
        if n == SNIPPET_SCAN:
            break
        before.append(m)
        if found(m.group()):
            words = list(before)
            break
    end = len(body)  # the passage runs to the end, punctuation included, unless more words follow
    for m in _WORD.finditer(body, words[-1].end() if words else 0):
        if len(words) == SNIPPET_WORDS:
            end = words[-1].end()
            break
        words.append(m)
    if not words:
        return [" ".join(body.split())] if body.strip() else []
    out, at = ["…" if body[:words[0].start()].strip() else ""], words[0].start()
    for m in words:
        if found(m.group()):
            out[-1] += body[at:m.start()]
            out += [m.group(), ""]
            at = m.end()
    out[-1] += body[at:end].rstrip() + ("…" if end < len(body) else "")
    return [s if i % 2 else _spaced(s) for i, s in enumerate(out)]


def _spaced(text: str) -> str:
    """Whitespace collapsed, but kept at either end: it separates a plain segment from the matches beside it."""
    inner = " ".join(text.split())
    if not inner:
        return " " if text else ""
    return (" " if text[0].isspace() else "") + inner + (" " if text[-1].isspace() else "")


# --- per kind: which hits may be opened, and what they show ------------------------------------------------------------


@dataclass(frozen=True)
class Reader:
    """Who searches: you (the default), or an agent, by its id and, with goals `assigned`, its reach (goals.reach).
    Which kinds it searches at all is `kinds_for`; within a kind, each resolver applies its read route's rule.
    `withheld`: the highest mark (a rank) it's handed; comments above it are kept from it, as the thread keeps them
    (agents.handable). You get all."""
    agent: int | None = None
    reach: frozenset[str] | None = None
    withheld: int = 2


YOU = Reader()
Resolve = Callable[[sqlite3.Connection, list, date, Reader], dict]  # refs, best first → {ref: hit} for those that may be opened


def kinds_for(scopes: frozenset[str]) -> tuple[str, ...]:
    """The kinds an agent with these scopes searches: those whose read route it may call (loam.tokens' gate), of
    AGENT_KINDS only. Events need `calendar` on top of `read`."""
    allowed = {"goal": "read" in scopes or "assigned" in scopes, "comment": "read" in scopes or "assigned" in scopes,
               "event": {"read", "calendar"} <= scopes, "contact": {"read", "contacts"} <= scopes, "message": "messages" in scopes,
               "article": "reading" in scopes, "highlight": "reading" in scopes}
    return tuple(k for k in AGENT_KINDS if allowed[k])


def _marks(values: list) -> str:
    return ",".join("?" * len(values))


def _goals(conn: sqlite3.Connection, refs: list[str], today: date, reader: Reader) -> dict:
    """A live goal in the reader's reach; a recurring one once per series, as its current or next occurrence (as Ctrl+K
    always showed it)."""
    rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM goal WHERE id IN ({_marks(refs)}) AND deleted_at IS NULL", refs)
            if reader.reach is None or r["id"] in reader.reach}
    shown = {g.get("_series") or g["id"]: g for g in goals.representatives(conn, [rows[r] for r in refs if r in rows], today)
             if goals.within(reader.reach, g)}  # the occurrence shown is in the reach too, not only the segment that matched
    found: dict[str, dict] = {}
    for ref in (r for r in refs if r in rows):
        key = recurrence.root_of(rows[ref]) if rows[ref]["recur_freq"] else ref
        if key in shown:
            found[ref] = shown.pop(key)  # once per series
    jsons = goals.serialize(conn, list(found.values()), today, reader.reach, reader.withheld)
    return {ref: {"id": j["id"], "title": j["title"], "goal": j} for ref, j in zip(found, jsons)}


def _comments(conn: sqlite3.Connection, refs: list[str], today: date, reader: Reader) -> dict:
    """A comment, under its goal while that lives and is in the reader's reach, unless it's marked above what the reader
    is handed: the goal's title, the goal to open, and its level (a rank; `restricted`: above `standard`)."""
    found: dict[str, dict] = {}
    marked: dict[str, int] = {}
    for r in conn.execute(f"SELECT id, goal_id, level FROM comment WHERE id IN ({_marks(refs)})", refs):
        if r["level"] > reader.withheld:
            continue
        try:
            goal = goals.find(conn, r["goal_id"])
        except NotFound:  # its goal was deleted, and its thread with it until it's restored
            continue
        if goals.within(reader.reach, goal):
            found[r["id"]] = goal
            marked[r["id"]] = r["level"]
    jsons = goals.serialize(conn, list(found.values()), today, reader.reach, reader.withheld)
    return {ref: {"id": ref, "title": j["title"], "goal": j, "restricted": marked[ref] > 0, "level": levels.LEVELS[marked[ref]]} for ref, j in zip(found, jsons)}


def _contacts(conn: sqlite3.Connection, refs: list[str], today: date, reader: Reader) -> dict:
    rows = conn.execute(f"SELECT id, name FROM contact WHERE id IN ({_marks(refs)})", refs)
    return {r["id"]: {"id": r["id"], "title": r["name"], "link": f"#/contacts/{r['id']}"} for r in rows}


def _events(conn: sqlite3.Connection, refs: list[int], today: date, reader: Reader) -> dict:
    """An event of a visible calendar of an enabled integration (GET /events' rule), with its JSON to open. A recurring
    one once, as its next instance (or its last), as a recurring goal is shown.

    staff-engineer: that instance may be one changed on its own (moved, renamed) whose text no longer has the word; the
    snippet still shows where it was found. Picking among the matching instances only would cost a match per series."""
    stands, instance = {}, {}  # each hit's event; each series' instance
    for r in store.events_shown(conn, refs):
        data = json.loads(r["data_json"])
        series = (r["source_id"], data["uid"]) if data.get("series") and data.get("uid") else None
        if series and series not in instance:
            instance[series] = store.series_instance(conn, *series, today)
        stands[r["id"]] = instance[series] if series else r["id"]
    rows = {r["id"]: r for r in store.events_shown(conn, list(set(stands.values())))}
    links = store.links_for(conn, list(rows.values()))
    # #private (by rule) when the event that matched is, or the one shown: the snippet is the first's text
    ruled = private_rules.events(conn, [*store.events_shown(conn, refs), *rows.values()])
    return {ref: {"id": i, "title": rows[i]["title"], "event": store.event_json(rows[i], links[(rows[i]["source_id"], rows[i]["remote_key"])]),
                  "private": ref in ruled or i in ruled}
            for ref, i in stands.items() if i in rows}


def _messages(conn: sqlite3.Connection, refs: list[int], today: date, reader: Reader) -> dict:
    """A message loam keeps (30 days), at its account's page: yours, or one the agent's grants let it read."""
    return {ref: {"id": m["id"], "title": m["content"]["subject"] or "(no subject)", "message": m,
                  "link": f"#/messages/{m['id']}"}  # the message view
            for ref, m in inbound.messages_shown(conn, refs, reader.agent).items()}


def _articles(conn: sqlite3.Connection, refs: list[int], today: date, reader: Reader) -> dict:
    """A Reader document loam shows, at its page; whether it's a book, which the @ finder says."""
    out = {}
    for ref, row in reading.items_shown(conn, refs).items():
        doc_id = row["remote_key"][4:]
        out[ref] = {"id": doc_id, "title": row["title"], "link": f"#/reader/{doc_id}", "book": reading.book(reading.data_of(row))}
    return out


def _highlights(conn: sqlite3.Connection, refs: list[int], today: date, reader: Reader) -> dict:
    """A highlight under its document, while loam shows that: the article opened at the passage."""
    rows = reading.items_shown(conn, refs)
    parent = {ref: json.loads(row["data_json"]).get("parent_id") for ref, row in rows.items()}
    docs = reading.documents_shown(conn, [p for p in parent.values() if isinstance(p, str)])
    out = {}
    for ref, row in rows.items():
        doc = docs.get(parent[ref])
        if doc is not None:
            hl_id = row["remote_key"][3:]
            out[ref] = {"id": hl_id, "title": doc["title"], "document_id": parent[ref], "link": f"#/reader/{parent[ref]}?h={hl_id}"}
    return out


def _conversations(conn: sqlite3.Connection, refs: list[str], today: date, reader: Reader) -> dict:
    """A conversation, at its page; whether it's archived, which the palette marks."""
    rows = conn.execute(f"SELECT id, title, archived_at FROM conversation WHERE id IN ({_marks(refs)})", refs)
    return {r["id"]: {"id": r["id"], "title": r["title"], "archived": r["archived_at"] is not None, "link": f"#/chat/{r['id']}"} for r in rows}


def _chat_messages(conn: sqlite3.Connection, refs: list[str], today: date, reader: Reader) -> dict:
    """A message, yours or an agent's reply, under its conversation's title: the conversation opened at the message;
    whether that's archived."""
    rows = conn.execute("SELECT m.id, m.conversation_id, c.title, c.archived_at FROM chat_message m JOIN conversation c ON c.id = m.conversation_id"
                        f" WHERE m.id IN ({_marks(refs)})", refs)
    return {r["id"]: {"id": r["id"], "title": r["title"], "archived": r["archived_at"] is not None,
                      "link": f"#/chat/{r['conversation_id']}?m={r['id']}"} for r in rows}


RESOLVE: dict[str, Resolve] = {"goal": _goals, "comment": _comments, "event": _events, "contact": _contacts, "message": _messages,
                                "article": _articles, "highlight": _highlights, "conversation": _conversations,
                                "chat_message": _chat_messages}


def find(conn: sqlite3.Connection, q: str, today: date, kinds: tuple[str, ...] = KINDS, limit: int = PER_KIND, *,
         reader: Reader) -> list[dict]:
    """The hits for `q` that `reader` may open, grouped by kind in KINDS order (only kinds with hits): at most `limit`
    each, each with its snippet. A candidate that can't be opened (a comment on a deleted goal, a series' other segment,
    a goal outside an agent's reach) makes way for the next one; nothing of it is read for the answer. A reader other
    than you gets no kind outside AGENT_KINDS, whichever are asked for: here, so no caller can forget it. `reader` has no
    default, so a caller that forgets to say who reads fails rather than reading as you."""
    if reader != YOU:
        kinds = tuple(k for k in kinds if k in AGENT_KINDS)
    match = match_expression(q)
    if match is None:
        return []
    picked: dict[str, list[tuple[int, dict]]] = {k: [] for k in kinds}
    # staff-engineer: only the kinds asked for are ranked, so what's in a kind an agent can't search costs it far less
    # time ("th" for a messages-only agent: 74 ms on the full seed before, 19 ms now, 7 ms with only the mailbox). The
    # FTS match itself still walks every kind's matches, and within a kind an agent with goals `assigned` still pays for
    # your matching goals before they're skipped: a timing difference of milliseconds, not a hit or a count. The upgrade,
    # if it ever matters: `kind` as an indexed column of search_fts (kind:goal AND …), or an index per kind.
    first = _candidates(conn, match, kinds, 0, _BATCH)
    for kind in kinds:
        pending, seen = [r for r in first if r["kind"] == kind], set()
        more = len(pending) == _BATCH  # the first batch was full: there may be more
        while pending and len(picked[kind]) < limit:
            batch, pending = pending[:_BATCH], pending[_BATCH:]
            hits = RESOLVE[kind](conn, [r["ref"] for r in batch], today, reader)
            for r in batch:
                hit = hits.get(r["ref"])
                if hit is not None and hit["id"] not in seen and len(picked[kind]) < limit:  # a series' segments, once
                    seen.add(hit["id"])
                    picked[kind].append((r["id"], hit))
            if not pending and more and len(picked[kind]) < limit:  # the rest of this kind's candidates, best first, in one query
                pending, more = _candidates(conn, match, (kind,), _BATCH, None), False
    ids = [doc for hits in picked.values() for doc, _ in hits]
    bodies = dict(conn.execute(f"SELECT id, body FROM search_doc WHERE id IN ({_marks(ids)})", ids).fetchall()) if ids else {}
    return [{"kind": kind, "hits": [hit | {"kind": kind, "snippet": snippet(bodies.get(doc, ""), q)} for doc, hit in picked[kind]]}
            for kind in kinds if picked[kind]]


# --- upkeep --------------------------------------------------------------------------------------------------------------


def _chunks(items: list, size: int) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def rebuild(conn: sqlite3.Connection) -> int:
    """Re-derive the whole index from its views and fix what differs: a document missing, changed or left over. It
    reads first, then writes only the differences, a hundred at a time, so writers never wait long. Returns how many it
    fixed: with the triggers working, none. A kind no longer indexed is dropped."""
    fixed = 0
    for kind in KINDS:
        view = f"search_{kind}"
        stale = [r[0] for r in conn.execute(
            f"SELECT v.ref FROM {view} v LEFT JOIN search_doc d ON d.kind = v.kind AND d.ref = v.ref"
            " WHERE d.id IS NULL OR d.title IS NOT v.title OR d.body IS NOT v.body")]
        stale += [r[0] for r in conn.execute(
            f"SELECT d.ref FROM search_doc d WHERE d.kind = ? AND NOT EXISTS (SELECT 1 FROM {view} v WHERE v.ref = d.ref)", (kind,))]
        for chunk in _chunks(stale, 100):
            with db.write(conn):
                for ref in chunk:
                    conn.execute("DELETE FROM search_doc WHERE kind = ? AND ref = ?", (kind, ref))
                    conn.execute(f"INSERT INTO search_doc (kind, ref, title, body) SELECT * FROM {view} WHERE ref = ?", (ref,))
        fixed += len(stale)
    with db.write(conn):
        fixed += conn.execute(f"DELETE FROM search_doc WHERE kind NOT IN ({_marks(list(KINDS))})", KINDS).rowcount
    return fixed


# --- HTTP ------------------------------------------------------------------------------------------------------------------

owner_router = APIRouter()  # /ui/api: yours
api_router = APIRouter()  # /api/v1: an agent's, any token (loam.tokens.ANY_SCOPE); what it finds is narrowed here
Conn = Annotated[sqlite3.Connection, Depends(get_db)]
Today = Annotated[date, Depends(get_today)]
Q = Annotated[str, Query(min_length=1, max_length=200)]
Limit = Annotated[int, Query(ge=1, le=20)]


def _with_notes(groups: list[dict], conn: sqlite3.Connection, q: str, principal: int, limit: int) -> list[dict]:
    """The groups, and the vaults' notes that match, last: they're no documents of this index (their text is in git,
    loam.notes), so they're matched apart, by title, path and first lines."""
    found = _note_hits(conn, q, principal, limit)
    return groups + ([{"kind": "note", "hits": found}] if found else [])


def _note_hits(conn: sqlite3.Connection, q: str, principal: int, limit: int) -> list[dict]:
    """Notes whose title, path or first lines have every word of `q` (each a prefix of a word there), in the vaults the
    caller may read: yours all, an agent's those it has a grant on that are on. A note under a hidden path (as the vault's
    hidden paths are now, whatever the last sync stored) is never one of them, nor a #private one for an agent that reads
    below `private`: the rule loam.notes.shown applies. Each says whether it's `private`. Titles first, then the
    newest."""
    words = [_fold(w) for w in _WORD.findall(q)][:WORDS_MAX]
    owner = principal == agents.OWNER_ID
    sees = notes.sees_private(conn, principal)
    vaults = {r["id"]: (r, vault.HIDDEN_ALWAYS if owner else vault.VaultConfig.model_validate(json.loads(r["config_json"])).hidden())
              for r in conn.execute("SELECT * FROM integration WHERE kind = 'vault'").fetchall()
              if owner or (r["enabled"] and agents.vault_level(conn, principal, r["id"]))}
    if not words or not vaults:
        return []
    found = []
    for r in conn.execute(f"SELECT i.remote_key, i.title, i.starts_at, json_extract(i.data_json, '$.excerpt') AS excerpt, s.integration_id,"
                          f" {notes.MARKED} AS private FROM item i JOIN integration_source s ON s.id = i.source_id WHERE i.item_type = 'note'"
                          f" AND s.integration_id IN ({_marks(list(vaults))})", list(vaults)):
        if vault.concealed(r["remote_key"], vaults[r["integration_id"]][1]) or (r["private"] and not sees):
            continue
        title = [_fold(w) for w in _WORD.findall(f"{r['title']} {r['remote_key']}")]
        body = [_fold(w) for w in _WORD.findall(r["excerpt"] or "")]
        if all(any(t.startswith(w) for t in title + body) for w in words):
            found.append((not all(any(t.startswith(w) for t in title) for w in words), r["starts_at"] or "", r))
    found.sort(key=lambda f: f[2]["remote_key"])
    found.sort(key=lambda f: f[1], reverse=True)
    found.sort(key=lambda f: f[0])
    return [{"kind": "note", "id": f"{r['integration_id']}:{r['remote_key']}", "title": r["title"], "vault_id": r["integration_id"],
             "vault": vaults[r["integration_id"]][0]["name"], "path": r["remote_key"], "private": bool(r["private"]), "snippet": snippet(r["excerpt"] or "", q),
             "link": f"#/knowledge/{r['integration_id']}/n/{quote(r['remote_key'], safe='')}"} for _, _, r in found[:limit]]


@owner_router.get("/search")
def get_search(conn: Conn, today: Today, q: Q, limit: Limit = PER_KIND):
    """Everything that matches `q`, grouped by kind, at most `limit` per kind, each with a snippet."""
    return {"q": q, "groups": _with_notes(find(conn, q, today, limit=limit, reader=YOU), conn, q, agents.OWNER_ID, limit)}


def _for_agent(hit: dict) -> dict:
    """What an agent gets of a hit: what to open it with by its own tools. Never a link into your browser, nor JSON its
    read route would give it anyway; a message's sender and provenance, since its subject and snippet are theirs."""
    out = {k: hit[k] for k in ("kind", "id", "title", "snippet")}
    if hit["kind"] == "comment":
        out["goal_id"] = hit["goal"]["id"]
    elif hit["kind"] == "highlight":
        out["document_id"] = hit["document_id"]
    elif hit["kind"] == "message":
        out |= {k: hit["message"][k] for k in ("account_id", "from", "provenance")}
    elif hit["kind"] == "note":
        out |= {"vault_id": hit["vault_id"], "path": hit["path"]}
    return out


def _raise_hits(conn: sqlite3.Connection, run_id: int | None, groups: list[dict], scopes: frozenset[str], cap: int) -> list[dict]:
    """A run's search raised to the highest level among the hits it's handed, by each hit's source (ADR 0066 section 4,
    loam.tokens.READS: `search`): all goals (with `read`; your share otherwise, which the gate raises by `led`), your
    contacts and library at their own levels, an event at its calendar's, a message at its account's, a note at its
    vault's. An event of a calendar above what the agent is handed (`cap`) is left out; the others' sources above it
    are out of its reach already (dormant grants and scopes, ADR 0066 section 3). A #private event or message (by
    rule: loam.private_rules) is `private`: left out below it (a message by inbound.messages_shown), else it raises."""
    own = levels.own(conn)
    calendars = {r["id"]: r for r in conn.execute("SELECT id, name, level FROM integration_source")}
    events = [g for g in groups if g["kind"] == "event"]
    for g in events:
        g["hits"] = [h for h in g["hits"] if max(levels.rank(calendars[h["event"]["source_id"]]["level"]),
                                                 private_rules.PRIVATE if h["private"] else 0) <= cap]
    found: list[tuple[int, str]] = []
    for g in groups:
        kind = g["kind"]
        for h in g["hits"]:
            if kind in ("goal", "comment") and "read" in scopes:
                found.append((levels.rank(own["goals"]), "all goals"))
            elif kind == "contact":
                found.append((levels.rank(own["contacts"]), "your contacts"))
            elif kind in ("article", "highlight"):
                found.append((levels.rank(own["reading"]), "your reading library"))
            elif kind == "event" and h["private"]:
                found.append((private_rules.PRIVATE, f"a #private event in {calendars[h['event']['source_id']]['name']}"))
            elif kind == "event":
                c = calendars[h["event"]["source_id"]]
                found.append((levels.rank(c["level"]), f"the calendar {c['name']}, {c['level']}"))
            elif kind == "message" and h["message"]["private"]:
                found.append((private_rules.PRIVATE, f"a #private message in {h['message']['account']}"))
            elif kind == "message" and (a := agents.account(conn, h["message"]["account_id"])) is not None:
                found.append((levels.rank(a["level"]), f"{a['name']}, a {a['level']} account"))
            elif kind == "note" and h["private"]:  # private, whatever its vault's level
                found.append((levels.rank("private"), f"a #private note in {h['vault']}"))
            elif kind == "note" and (v := agents.vault(conn, h["vault_id"])) is not None:
                found.append((levels.rank(agents.vault_level_of(v)), f"{v['name']}, a {agents.vault_level_of(v)} vault"))
            elif kind not in ("goal", "comment"):  # a hit whose source is gone, or a kind this doesn't know: fail closed
                found.append((cap, "a search hit loam can't place"))
    if found:
        agents.taint(conn, run_id, *max(found, key=lambda f: f[0]))
    return [g for g in groups if g["hits"]]


@api_router.get("/search")
def get_agent_search(conn: Conn, today: Today, request: Request, q: Q, limit: Limit = PER_KIND, offset: Annotated[int, Query(ge=0)] = 0):
    """What matches `q` among what this agent may read, by each kind's own read route's rule: goals and their comments
    with read (all) or assigned (its reach), events with read and calendar, contacts with contacts, messages on the
    accounts and resources its grants name, articles and highlights with reading; never your chats (OWNER_KINDS),
    whatever its scopes. No other hit, excerpt or count; response time still varies slightly with the size of other
    kinds (ADR 0017). A marked comment's hit raises the run to its level, and one above what the agent is handed
    (agents.handable) is left out, as the thread does (ADR 0066). Within the answer budget: the hits, kind by kind in the groups'
    order, from `offset`, as many as fit, `next_offset` reading on; a group a page doesn't reach isn't in it.
    staff-engineer: filled, not each hit cut, since a hit is small (a title and SNIPPET_WORDS words) but 8 kinds of
    `limit` 20 are 160 of them, about 250 bytes each to fit: too little to cut a title to. A run that restricts does so
    for every hit found, on any page, as before."""
    scopes = request.state.scopes
    agent, run_id = request.state.principal, request.state.in_run
    seen = goals.visible(conn, agent, scopes)  # all goals, or its reach; less a #private one below private
    reach = None if seen is None else frozenset(seen)
    groups = find(conn, q, today, kinds_for(scopes), limit, reader=Reader(agent, reach, agents.handable(conn, agent, run_id)))
    if "notes" in scopes:  # a vault's notes, those it has a grant on
        groups = _with_notes(groups, conn, q, agent, limit)
    agents.taint(conn, run_id, max((levels.rank(h["level"]) for g in groups for h in g["hits"] if "level" in h), default=0), "a comment it found")
    if any((h.get("goal") or {}).get("private") for g in groups for h in g["hits"]):  # found, so read
        agents.taint(conn, run_id, levels.rank("private"), "a #private goal")
    groups = _raise_hits(conn, run_id, groups, scopes, agents.handable(conn, agent, run_id))
    hits = [(g["kind"], _for_agent(h)) for g in groups for h in g["hits"]]

    def answer(page, after) -> dict:
        grouped: dict[str, list] = {}
        for kind, hit in page:
            grouped.setdefault(kind, []).append(hit)
        return {"q": q, "groups": [{"kind": k, "hits": h} for k, h in grouped.items()], "next_offset": after}
    return fill(hits, offset, len(hits), answer)
