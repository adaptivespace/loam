"""The daily review (ADR 0031): today's set, picked once a day and kept; the answers and when each brings a
highlight back; Undo, Not again and Put back; what leaves the set; a detached library's highlights in it; and
that it's yours alone: no agent route, MCP tool or search sees it."""

import re
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from detached import HL, HL_ARCH, NOW, lib  # noqa: F401  (fixtures)
from test_mcp import bearer
from loam import db, highlights, mcp, reading, review
from loam.integrations import library as library_kind
from loam.integrations import store

R, API = "/ui/api/reading", "/api/v1"
TZ = ZoneInfo("Europe/Berlin")  # conftest's


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def clock(app):
    """clock(days) sets loam's now that many days after NOW."""
    def at(days: float = 0) -> None:
        app.state.integrations.clock = lambda: NOW + timedelta(days=days)
    at()
    return at


def doc(conn, title: str = "On choosing", **fields) -> str:
    return reading.add_document(conn, NOW - timedelta(days=60), title=title, html=f"<p>{title}.</p>", **fields)


def hl(conn, doc_id: str, days_old: float, content: str | None = None) -> str:
    """A highlight of the library's made `days_old` days before NOW. Returns its id."""
    made = (NOW - timedelta(days=days_old)).isoformat()
    item = library_kind.highlight({"id": library_kind.new_id(), "parent_id": doc_id, "content": content or f"Passage {days_old}",
                                   "created_at": made, "updated_at": made})
    with db.write(conn):
        store.store_item(conn, reading.ensure_library(conn), library_kind.Library, item, item.remote_key)
    return item.data["id"]


def today(owner) -> dict:
    got = owner.get(f"{R}/review")
    assert got.status_code == 200, got.text
    return got.json()


def ids(state: dict) -> list[str]:
    return [h["id"] for h in state["highlights"]]


def row(conn, hl_id: str):
    return conn.execute("SELECT r.* FROM highlight_review r JOIN item i ON i.id = r.item_id WHERE i.remote_key = ?", (f"hl:{hl_id}",)).fetchone()


def answer(owner, hl_id: str, how: str = "keep") -> dict:
    got = owner.post(f"{R}/review/{hl_id}", json={"answer": how})
    assert got.status_code == 200, got.text
    return got.json()


# --- the picker ----------------------------------------------------------------------------------------------------------


def c(item_id: int, doc: str, made: date, due: date | None = None, excluded: bool = False) -> review.Candidate:
    return review.Candidate(item_id, doc, datetime(made.year, made.month, made.day, 9, tzinfo=TZ), due, excluded)


def test_the_most_overdue_come_first_then_the_never_reviewed_a_week_old_newest_first_two_of_a_document_at_most():
    day = date(2026, 10, 20)
    found = [
        c(1, "a", date(2026, 1, 1), due=date(2026, 10, 2)),
        c(2, "a", date(2026, 1, 1), due=date(2026, 10, 1)),
        c(3, "a", date(2026, 1, 1), due=date(2026, 10, 19)),  # a third of `a`: left out
        c(4, "b", date(2026, 1, 1), due=date(2026, 10, 21)),  # not due yet
        c(5, "b", date(2026, 1, 1), due=date(2026, 9, 1), excluded=True),  # Not again
        c(6, "c", date(2026, 10, 1)),  # never reviewed
        c(7, "d", date(2026, 10, 13)),  # a week old today
        c(8, "e", date(2026, 10, 14)),  # six days: not yet
        c(9, "b", date(2026, 9, 1)),
    ]
    assert review.pick(found, day, 10) == [2, 1, 7, 6, 9]
    assert review.pick(found, day, 3) == [2, 1, 7]
    assert review.pick(list(reversed(found)), day, 10) == [2, 1, 7, 6, 9]  # the order they come in doesn't matter
    assert review.pick(found, day, 5, taken={2, 7}) == [1, 3, 6, 9]  # One more: besides today's, two of a document again
    assert review.pick(found, day + timedelta(days=1), 10) == [2, 1, 4, 8, 7, 6, 9]


# --- today's set ---------------------------------------------------------------------------------------------------------


def test_the_set_is_picked_once_a_day_kept_and_new_the_next(owner, conn, clock):
    docs = [doc(conn, f"Doc {n}") for n in range(4)]
    made = [hl(conn, docs[n % 4], 8 + n) for n in range(8)]  # 8 to 15 days old, two per document
    young = hl(conn, docs[0], 6)  # under a week: not yet
    first = today(owner)
    assert ids(first) == made[:5] and first["left"] == 5 and first["reviewed"] == 0 and first["date"] == "2026-10-20"
    assert first["highlights"][0]["document"] == {"id": docs[0], "title": "Doc 0", "author": None, "site_name": None, "highlights_only": False, "category": "article"}
    assert first["highlights"][0]["done"] is False and first["highlights"][0]["content"] == "Passage 8"

    newer = hl(conn, docs[3], 7.5)  # newer than all of them, a week old: tomorrow's, not today's
    assert today(owner) == first  # reloaded: the same set
    answer(owner, made[0])
    assert ids(today(owner)) == made[:5] and today(owner)["left"] == 4

    clock(1)  # tomorrow: the young one is a week old now, made[0] isn't due for two weeks, and the rest come newest first
    assert ids(today(owner)) == [young, newer, *made[1:4]]
    assert [tuple(r) for r in conn.execute("SELECT day FROM review_day")] == [("2026-10-21",)]  # only today's is kept


def test_its_size_follows_the_setting_from_the_next_day(owner, conn, clock):
    made = [hl(conn, doc(conn, f"Doc {n}"), 10 + n) for n in range(7)]
    assert owner.get(f"{R}/review/settings").json() == {"daily": 5}
    assert len(ids(today(owner))) == 5
    for bad in (0, 21, 2.5):
        assert owner.put(f"{R}/review/settings", json={"daily": bad}).status_code == 422
    assert owner.put(f"{R}/review/settings", json={"daily": 2}).json() == {"daily": 2}
    assert len(ids(today(owner))) == 5  # today's set as it was picked
    clock(1)  # none answered: the newest again
    assert ids(today(owner)) == made[:2]


def test_one_more_adds_five_picked_the_same_way(owner, conn, clock):
    made = [hl(conn, doc(conn, f"Doc {n}"), 10 + n) for n in range(12)]
    first = today(owner)
    more = owner.post(f"{R}/review/more").json()
    assert ids(more) == made[:10] and more["left"] == 10
    assert ids(owner.post(f"{R}/review/more").json()) == made  # the last two
    assert ids(owner.post(f"{R}/review/more").json()) == made  # nothing else: as it was
    assert ids(first) == made[:5]


# --- answers -------------------------------------------------------------------------------------------------------------


def test_each_answer_sets_when_it_comes_back(owner, conn, clock):
    keep, more, less, never = (hl(conn, doc(conn, f"Doc {n}"), 10 + n) for n in range(4))
    assert ids(today(owner)) == [keep, more, less, never]
    for hl_id, how in ((keep, "keep"), (more, "more"), (less, "less"), (never, "never")):
        after = answer(owner, hl_id, how)
    assert after["left"] == 0 and after["reviewed"] == 4 and all(h["done"] for h in after["highlights"])
    got = {h: tuple(row(conn, h))[2:] for h in (keep, more, less, never)}  # due, interval, reviewed_on, times, excluded
    assert got == {keep: ("2026-11-03", 14, "2026-10-20", 1, 0), more: ("2026-10-23", 3, "2026-10-20", 1, 0),
                   less: ("2026-11-17", 28, "2026-10-20", 1, 0), never: ("2026-10-27", 7, "2026-10-20", 1, 1)}
    again = owner.post(f"{R}/review/{keep}", json={"answer": "keep"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "answered"
    assert owner.post(f"{R}/review/{keep}", json={"answer": "sometimes"}).status_code == 422

    clock(3)  # `more` is due: More often again halves 3 to 1, and never less
    assert ids(today(owner)) == [more]
    answer(owner, more, "more")
    assert tuple(row(conn, more))[2:5] == ("2026-10-24", 1, "2026-10-23")
    clock(4)
    answer(owner, more, "more")
    assert tuple(row(conn, more))[2:6] == ("2026-10-25", 1, "2026-10-24", 3)
    with db.write(conn):  # far along: Keep and Less often stop at 180 days
        conn.execute("UPDATE highlight_review SET interval_days = 120, due = '2026-10-24' WHERE item_id = (SELECT id FROM item WHERE remote_key = ?)", (f"hl:{less}",))
    clock(5)
    assert ids(today(owner)) == [less, more]
    answer(owner, less, "less")
    assert tuple(row(conn, less))[2:4] == ((date(2026, 10, 25) + timedelta(days=180)).isoformat(), 180)


def test_only_todays_highlights_take_an_answer(owner, conn, clock):
    d = doc(conn)
    old, young = hl(conn, d, 10), hl(conn, d, 2)
    assert ids(today(owner)) == [old]
    refused = owner.post(f"{R}/review/{young}", json={"answer": "keep"})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "not_today" and row(conn, young) is None
    assert owner.post(f"{R}/review/{'0' * 26}", json={"answer": "keep"}).status_code == 404


def test_undo_puts_back_the_last_answer_as_it_was_and_where_it_was(owner, conn, clock):
    first, second = hl(conn, doc(conn, "A"), 10), hl(conn, doc(conn, "B"), 11)
    answer(owner, first)
    undone = owner.delete(f"{R}/review/{first}")
    assert undone.status_code == 200 and row(conn, first) is None  # never reviewed, as before
    assert [(h["id"], h["done"]) for h in undone.json()["highlights"]] == [(first, False), (second, False)] and undone.json()["left"] == 2

    answer(owner, first)
    clock(14)  # due again: kept, and undone back to how it was
    assert ids(today(owner)) == [first, second]
    answer(owner, first, "never")
    assert row(conn, first)["excluded"] == 1
    owner.delete(f"{R}/review/{first}")
    assert tuple(row(conn, first))[2:] == ("2026-11-03", 14, "2026-10-20", 1, 0)
    answer(owner, first, "less")
    answer(owner, second)
    late = owner.delete(f"{R}/review/{first}")  # only the last answer
    assert late.status_code == 409 and late.json()["error"]["code"] == "not_last" and row(conn, first)["interval_days"] == 56
    assert owner.delete(f"{R}/review/{second}").status_code == 200 and owner.delete(f"{R}/review/{second}").status_code == 409


def test_not_again_takes_it_out_and_put_back_brings_it_back(owner, conn, clock):
    d = doc(conn)
    gone, kept = hl(conn, d, 10), hl(conn, d, 11)
    answer(owner, gone, "never")
    answer(owner, kept, "more")
    assert owner.get(f"{R}/review/excluded", params={"document_id": d}).json() == {"highlight_ids": [gone]}
    assert owner.get(f"{R}/review/excluded", params={"document_id": "0" * 26}).status_code == 404
    assert highlights.highlight_row(conn, gone)  # the highlight stays
    clock(30)
    assert ids(today(owner)) == [kept]
    assert owner.patch(f"{R}/review/{gone}", json={"excluded": True}).status_code == 422
    assert owner.patch(f"{R}/review/{gone}", json={"excluded": False}).json() == {"highlight_ids": []}
    clock(31)
    assert ids(today(owner)) == [kept, gone]  # both overdue, `kept` the longer


# --- what leaves -----------------------------------------------------------------------------------------------------------


def test_a_deleted_highlight_or_document_leaves_the_set_and_takes_its_row(owner, conn, clock):
    a, b = doc(conn, "A"), doc(conn, "B")
    one, two, three = hl(conn, a, 10), hl(conn, a, 11), hl(conn, b, 12)
    answer(owner, one, "more")
    answer(owner, three, "more")
    assert owner.delete(f"{R}/highlights/{one}").status_code == 204
    assert row(conn, one) is None and ids(today(owner)) == [two, three]
    assert owner.delete(f"{R}/documents/{b}").status_code == 204
    assert row(conn, three) is None and ids(today(owner)) == [two]
    assert conn.execute("SELECT COUNT(*) FROM highlight_review").fetchone()[0] == 0


def test_a_highlight_deleted_while_the_set_is_read_shows_or_goes_whole(owner, conn, clock, monkeypatch):
    """The set read what's still reviewable, then the highlights, in separate statements. A highlight deleted
    between them (in another tab, say) was still in the set but no longer found: the page failed (a KeyError, 500).
    One snapshot now: it shows as it was, and is gone at the next look."""
    a = doc(conn, "A")
    one, two = hl(conn, a, 10), hl(conn, a, 11)
    assert ids(today(owner)) == [one, two]  # the day's set is picked: `candidates` is asked by `state` alone from here
    reviewable = review.candidates

    def meanwhile(c, tz):
        out = reviewable(c, tz)
        with db.write(conn):
            conn.execute("DELETE FROM item WHERE remote_key = ?", (f"hl:{one}",))
        return out

    monkeypatch.setattr(review, "candidates", meanwhile)
    assert ids(today(owner)) == [one, two]
    monkeypatch.undo()
    assert ids(today(owner)) == [two]


def test_feed_and_excluded_highlights_never_come_archived_ones_do(owner, conn, clock):
    fed = doc(conn, "From a feed", feed_id=1)
    archived = doc(conn, "Done with")
    hl(conn, fed, 10)
    kept = hl(conn, archived, 11)
    assert owner.patch(f"{R}/documents/{archived}", json={"location": "archive"}).status_code == 200
    assert ids(today(owner)) == [kept]
    answer(owner, kept, "never")
    clock(100)
    assert ids(today(owner)) == []
    assert today(owner) | {"date": None} == {"date": None, "highlights": [], "left": 0, "reviewed": 0, "tomorrow": 0}


def test_a_detached_librarys_highlights_are_reviewed_as_any(owner, conn, lib):
    """The detach kept every item's id: their highlights come back in the review, the Inbox's and Archive's."""
    first = today(owner)
    assert sorted(ids(first)) == [HL, HL_ARCH]
    answer(owner, HL, "less")
    assert row(conn, HL)["times"] == 1
    assert {h["id"]: h["done"] for h in today(owner)["highlights"]} == {HL: True, HL_ARCH: False}


# --- yours alone -----------------------------------------------------------------------------------------------------------


def test_no_agent_reaches_your_review_through_any_route_tool_or_search(app, owner, conn, clock, mint):
    d = doc(conn)
    one = hl(conn, d, 10, "A quokka passage")
    answer(owner, one, "never")
    omni = bearer(app, mint("omni", "read", "write", "calendar", "contacts", "reading")["token"])

    named = [r for r in iter_route_contexts(app.routes) if isinstance(r.original_route, APIRoute) and "review" in r.path
             and not r.path.startswith("/ui/api/")]
    # GitHub's pull request reviews are other people's reviews on GitHub, read with the account's token
    # (loam.github_read), or your own, which an agent submits as you through Approvals (loam.github_act):
    # none of your Reading Review's data. They're told apart by the module that serves them, their prefix and their end,
    # all three; any other route named so, wherever it is, fails.
    github_reviews = {"loam.github_read", "loam.github_act"}
    assert [r.path for r in named if r.original_route.endpoint.__module__ not in github_reviews or not r.path.startswith(f"{API}/github/")
            or not r.path.endswith("/pulls/{number}/reviews")] == []
    for path in ("/review", "/review/settings", f"/review/excluded?document_id={d}"):
        assert omni.get(f"{API}/reading{path}").status_code == 404
        assert omni.get(f"{R}{path}").status_code in (401, 403)
    assert omni.post(f"{R}/review/{one}", json={"answer": "keep"}).status_code in (401, 403)
    got = omni.get(f"{API}/reading/highlights", params={"document_id": d}).json()["highlights"]
    assert [h["id"] for h in got] == [one] and not [k for k in got[0] if re.search("review|exclu|due|interval", k)]

    tools = omni.rpc("tools/list").json()["result"]["tools"]
    # Submitting a GitHub pull request review is the one tool named so, by its exact name: it says nothing
    # of your Reading Review or its highlights.
    github_review = "review_github_pull_request"
    assert not [t["name"] for t in tools if "review" in t["name"] and t["name"] != github_review or "daily review" in t.get("description", "").lower()]
    [submit] = [t for t in mcp.TOOLS if t.name == github_review]
    assert not re.search("daily review|highlight|reading review|spaced", submit.description, re.I)
    kinds = {r[0] for r in conn.execute("SELECT DISTINCT kind FROM search_doc")}
    assert kinds == {"article", "highlight"}  # the highlight's own entry; nothing of its review
    assert not conn.execute("SELECT 1 FROM search_doc WHERE body LIKE '%exclu%' OR title LIKE '%review%'").fetchone()
