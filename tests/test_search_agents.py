"""Systemwide search for agents: GET /api/v1/search and the MCP tool `search`. Each hit is narrowed by the
rule of its kind's own read route, so an agent finds only what it could open, and nothing of the rest: not an excerpt,
not a count."""

import json
from contextlib import closing
from datetime import timedelta

import pytest

from fake_channel import FakeChannel
from conftest import cleared
from test_gateway import grant
from test_inbound import fake, message, ready, resources, sync  # noqa: F401 (fake: a fixture)
from test_integrations import INT, NOW, IcsRemote, drive
from test_mcp import Agent, bearer
from loam import db

UI, API = "/ui/api", "/api/v1"
WORD = "zanzibar"  # in everything below, and nowhere else


@pytest.fixture
def make(app, owner):
    """make(name, *scopes) → an Agent with a token of its own; .id is its id."""
    def new(name: str, *scopes: str) -> Agent:
        made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": name, "scopes": list(scopes)}))
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


def found(agent: Agent, q: str = WORD) -> dict[str, list[dict]]:
    r = agent.get(f"{API}/search", params={"q": q})
    assert r.status_code == 200, r.text
    return {g["kind"]: g["hits"] for g in r.json()["groups"]}


def titles(agent: Agent, q: str = WORD) -> dict[str, list[str]]:
    return {k: sorted(h["title"] for h in hits) for k, hits in found(agent, q).items()}


@pytest.fixture
def planner(owner, make):
    """Assistant (goals `assigned`) has one goal of her own, with a comment; yours has a private note and a comment."""
    assistant = make("assistant", "assigned", "write")
    owner.post(f"{UI}/goals", json={"title": "Your plan", "horizon": "day", "date": "2026-10-20",
                                    "notes_md": f"{WORD}: the private reason, never hers"})
    yours = owner.get(f"{UI}/goals", params={"q": "Your plan"}).json()["goals"][0]
    owner.post(f"{UI}/goals/{yours['id']}/comments", json={"body_md": f"{WORD} salary figures"})
    hers = owner.post(f"{UI}/goals", json={"title": f"Book the {WORD} ferry", "horizon": "day", "date": "2026-10-20",
                                           "assignee_id": assistant.id}).json()
    owner.post(f"{UI}/goals/{hers['id']}/comments", json={"body_md": f"The {WORD} timetable is out"})
    return assistant, yours, hers


def test_with_only_assigned_an_agent_finds_its_own_goals_and_none_of_yours(planner):
    assistant, yours, hers = planner
    hits = found(assistant)
    assert list(hits) == ["goal", "comment"]
    assert [h["id"] for h in hits["goal"]] == [hers["id"]] and [h["goal_id"] for h in hits["comment"]] == [hers["id"]]
    assert set(hits["goal"][0]) == {"kind", "id", "title", "snippet"} and set(hits["comment"][0]) == {"kind", "id", "title", "snippet", "goal_id"}
    raw = assistant.get(f"{API}/search", params={"q": WORD}).text
    assert "private reason" not in raw and "salary" not in raw and yours["id"] not in raw  # no excerpt, no id of yours
    # Each hit opens by its own route, as the agent may.
    assert assistant.get(f"{API}/goals/{hits['goal'][0]['id']}").status_code == 200
    assert assistant.get(f"{API}/goals/{hits['comment'][0]['goal_id']}/comments").status_code == 200


def test_with_read_an_agent_finds_every_goal_and_comment(planner, make):
    reader = make("rita", "read")
    assert titles(reader) == {"goal": ["Book the zanzibar ferry", "Your plan"], "comment": ["Book the zanzibar ferry", "Your plan"]}
    assert found(make("wanda", "write")) == {}  # neither read nor assigned: nothing of the goals


def test_a_series_hit_shows_only_an_occurrence_in_the_readers_reach(tmp_path):
    """A series split in two: a reach holding only the first segment (the one that matched) doesn't get the occurrence
    that stands for the series now, which the second segment makes and GET /goals/{id} would answer 404. Reach is
    series-wide today (assignee, creator, mention), so this guards the rule rather than a case the API can make."""
    from datetime import date

    from loam import goals, search
    from loam.agents import OWNER_ID
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        db.migrate(conn)
        first = goals.create(conn, {"title": f"{WORD} standup", "horizon": "day", "date": date(2026, 1, 1), "recur": {"freq": "daily"}}, OWNER_ID)[0]
        root = first["_series"]
        goals.update(conn, f"recurrence:{root}:2026-02-01", {"title": f"{WORD} standup, changed"}, OWNER_ID, apply="following")
        today = date(2026, 10, 20)
        mine = search.Reader(5, frozenset({root}))
        assert search._goals(conn, [root], today, mine) == {}
        everything = search._goals(conn, [root], today, search.YOU)
        assert [h["title"] for h in everything.values()] == [f"{WORD} standup, changed"]


def test_an_agent_ranks_only_the_kinds_it_may_search(planner, make, monkeypatch):
    from loam import search
    asked = []
    real = search._candidates
    monkeypatch.setattr(search, "_candidates", lambda conn, match, kinds, skip, take: asked.extend(r["kind"] for r in real(conn, match, kinds, skip, take)) or real(conn, match, kinds, skip, take))
    found(make("mo", "write", "reading"))
    assert asked == []  # your goals and comments match, and aren't even ranked for it


def test_a_kind_filled_from_its_first_batch_asks_for_no_more(tmp_path, monkeypatch):
    """The rest of a kind's candidates are fetched only while it still has room: once eight are shown, one query was it."""
    from datetime import date

    from loam import goals, search
    from loam.agents import OWNER_ID
    with closing(db.connect(str(tmp_path / "t.db"))) as conn:
        db.migrate(conn)
        for i in range(60):  # more than the first batch
            goals.create(conn, {"title": f"{WORD} {i}", "horizon": "life"}, OWNER_ID)
        calls = []
        real = search._candidates
        monkeypatch.setattr(search, "_candidates", lambda *a: calls.append(a[2]) or real(*a))
        assert len(search.find(conn, WORD, date(2026, 10, 20), reader=search.YOU)[0]["hits"]) == 8
        assert calls == [search.KINDS]


def test_a_mention_shares_a_goal_and_so_its_hits(owner, planner):
    assistant, yours, _ = planner
    owner.post(f"{UI}/goals/{yours['id']}/comments", json={"body_md": "@assistant have a look"})
    assert titles(assistant)["goal"] == ["Book the zanzibar ferry", "Your plan"]  # as GET /goals/{id} now lets her


@pytest.fixture
def calendar(owner, app, monkeypatch):
    remote = IcsRemote(monkeypatch)
    remote.text = remote.text.replace("DESCRIPTION:Daily sync", f"DESCRIPTION:{WORD.title()} daily sync")  # the weekly standup's
    app.state.integrations.transport = remote.transport
    app.state.integrations.clock = lambda: NOW
    iid = owner.post(INT, json={"code": owner.code(), **remote.body, "name": "Work", "permission": "read"}).json()["id"]
    assert owner.post(f"{INT}/{iid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{iid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    return iid


def test_without_calendar_no_events(calendar, make):
    assert "event" not in found(make("rita", "read"))
    assert "event" not in found(make("cal", "write", "calendar"))  # it can't read events: GET /events needs read
    planner = make("pia", "read", "write", "calendar")
    [hit] = found(planner)["event"]  # a weekly series: once
    assert hit["title"].startswith("Team standup") and planner.get(f"{API}/events/{hit['id']}").status_code == 200


def test_without_contacts_no_contacts(owner, make):
    owner.post(f"{UI}/contacts", json={"name": "Ana", "context_md": f"Met in {WORD}"})
    assert "contact" not in found(make("rita", "read"))
    clerk = make("cleo", "read", "contacts")
    [hit] = found(clerk)["contact"]
    assert set(hit) == {"kind", "id", "title", "snippet"}  # no link into your browser
    assert hit["title"] == "Ana" and clerk.get(f"{API}/contacts/{hit['id']}").status_code == 200


def test_messages_only_on_granted_accounts(app, owner, make):
    granted = ready(app, owner, "team@", "shared")
    other = ready(app, owner, "owner@", "yours")
    FakeChannel.inbox.clear()
    message("1", "eve@example.org", f"{WORD} offsite", "Agenda attached.")
    sync(app, granted)
    FakeChannel.inbox.clear()
    message("2", "bob@example.org", "Private", f"The {WORD} bank details")
    sync(app, other)
    mo = make("mo", "write")
    assert found(mo) == {}  # no grant: no messages
    assert grant(owner, mo, {"account_id": granted, "level": "read"}).status_code == 200
    [hit] = found(mo)["message"]
    assert (hit["title"], hit["account_id"], hit["from"], hit["provenance"]) == (f"{WORD} offsite", granted, "eve@example.org", "unknown")
    assert "bank" not in mo.get(f"{API}/search", params={"q": WORD}).text
    assert mo.get(f"{API}/messages", params={"account_id": granted}).status_code == 200
    # A grant narrowed to a resource the message isn't in: nothing, and not a word of it.
    follow_up = resources(owner, granted)["Follow-up"]  # the message is in the Inbox
    assert grant(owner, mo, {"account_id": granted, "level": "read", "resources": [follow_up]}).status_code == 200
    assert found(mo) == {} and "offsite" not in mo.get(f"{API}/search", params={"q": WORD}).text
    # The whole account again, then switched off: nothing.
    assert grant(owner, mo, {"account_id": granted, "level": "read"}).status_code == 200
    assert list(found(mo)) == ["message"]
    assert owner.patch(f"{UI}/accounts/{granted}", json={"enabled": False}).status_code == 200
    assert found(mo) == {}


@pytest.fixture
def library(owner, app, settings):
    """The library, with an article and a highlight's note that have the word."""
    from loam import reading
    with closing(db.connect(settings.db_path)) as conn:
        doc = reading.add_document(conn, NOW - timedelta(days=2), title="Island notes", html=f"<p>The {WORD} channel at dawn.</p>")
    made = owner.post(f"{UI}/reading/documents/{doc}/highlights", json={"content": "The", "notes": f"as on {WORD}"})
    assert made.status_code == 201, made.text
    return doc


def test_without_reading_no_articles_or_highlights(library, make):
    assert found(make("rita", "read")) == {}
    librarian = make("lib", "reading", "write")  # reading doesn't need read
    assert list(found(librarian)) == ["article", "highlight"]
    [hl] = found(librarian)["highlight"]
    assert hl["document_id"] and librarian.get(f"{API}/reading/documents/{hl['document_id']}").status_code == 200


def test_one_query_finds_a_word_wherever_loam_keeps_it(app, owner, planner, calendar, library):
    """The Done when: a goal's notes, a comment, an event's description, a contact's history, an article's text, a
    highlight's note and a message's snippet, in one query, yours."""
    ana = owner.post(f"{UI}/contacts", json={"name": "Ana"}).json()
    owner.post(f"{UI}/contacts/{ana['id']}/history", json={"text": f"Back from {WORD}"})
    mail = ready(app, owner, "owner@", "yours")
    FakeChannel.inbox.clear()
    message("1", "eve@example.org", "Photos", f"From the {WORD} trip")
    sync(app, mail)
    groups = owner.get(f"{UI}/search", params={"q": WORD}).json()["groups"]
    assert [g["kind"] for g in groups] == ["goal", "comment", "event", "contact", "message", "article", "highlight"]
    assert all(WORD in "".join(h["snippet"]).lower() or WORD in h["title"].lower() for g in groups for h in g["hits"])


def test_the_mcp_tool_answers_as_the_route(planner):
    assistant, _, hers = planner
    listed = [t["name"] for t in assistant.rpc("tools/list").json()["result"]["tools"]]
    assert "search" in listed
    error, answer = assistant.tool("search", q=WORD)
    assert not error and answer == assistant.get(f"{API}/search", params={"q": WORD}).json()
    error, answer = assistant.tool("search", q="")
    assert error and answer["error"]["code"] in ("invalid", "validation")


def test_the_route_needs_a_token(client):
    assert client.get(f"{API}/search", params={"q": WORD}).status_code == 401


def test_an_excerpt_is_never_read_for_a_hidden_hit(planner, app, settings, monkeypatch):
    """The snippet is made only for what is shown: a goal outside the reach is never read for an answer."""
    from loam import search
    assistant, yours, _ = planner
    seen = []
    real = search.snippet
    monkeypatch.setattr(search, "snippet", lambda body, q: seen.append(body) or real(body, q))
    found(assistant)
    assert seen and not any("private reason" in b or "salary" in b for b in seen)
    with closing(db.connect(settings.db_path)) as conn:  # the index has them: it's the answer that doesn't
        assert conn.execute("SELECT count(*) FROM search_doc WHERE body LIKE '%private reason%'").fetchone()[0] == 1
    assert json.dumps(found(assistant)).count(WORD) >= 2
