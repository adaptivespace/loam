"""Your Inbox (ADR 0030): entries a source adds (once per source and key), placed on a horizon as a goal of yours or
dismissed; the owner's routes; and the rule that your Inbox never triggers agents: no inbox item, no due run, no ring of
the wake bell, whatever an entry says, and no agent reads an entry."""

import re
from contextlib import closing
from datetime import date

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from test_mcp import Agent, bearer, run_as
from loam import db, secrets, unplanned
from loam.errors import Invalid
from loam.http import get_today

UI, API = "/ui/api", "/api/v1"
TODAY = date(2026, 10, 21)  # a Wednesday
WORD = "quokka"  # in every entry the agents mustn't read, and nowhere else


@pytest.fixture(autouse=True)
def setup(app, monkeypatch):
    app.dependency_overrides[get_today] = lambda: TODAY
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)  # so an agent can be due and start
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def make(app, owner):
    """make(name, *scopes) → an Agent with a token of its own; .id is its id. No schedule: only its inbox makes it due."""
    def new(name: str, *scopes: str) -> Agent:
        made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": name, "scopes": list(scopes)}))
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])


def entries(owner, state: str = "open") -> list[dict]:
    r = owner.get(f"{UI}/unplanned", params={"state": state})
    assert r.status_code == 200, r.text
    return r.json()["entries"]


def place(owner, entry_id: int, **body) -> dict:
    r = owner.post(f"{UI}/unplanned/{entry_id}/plan", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def goal_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM goal").fetchone()[0]


# --- entries -----------------------------------------------------------------------------------------------------------


def test_the_same_source_and_key_is_one_entry_changed_by_each_add(conn, owner):
    first = unplanned.add(conn, "github", "owner/project#225", "Read the GitHub issue")
    assert unplanned.add(conn, "github", "owner/project#225", "Read the  GitHub\nissue again", link="https://github.com/x", tags=["Work"],
                         horizon="week") == first
    other = unplanned.add(conn, "notes", "owner/project#225", "Another source's item of that key")
    assert [(e["id"], e["source"], e["title"], e["link"], e["tags"], e["horizon"], e["state"]) for e in entries(owner)] == [
        (other, "notes", "Another source's item of that key", None, [], None, "open"),  # newest first
        (first, "github", "Read the GitHub issue again", "https://github.com/x", ["Work"], "week", "open"),
    ]


@pytest.mark.parametrize("given, why", [
    ({"title": "  \n "}, "title"),
    ({"title": "x" * 1001}, "title"),
    ({"link": "javascript:alert(1)"}, "link"),
    ({"link": "https:///no-host"}, "link"),
    ({"link": "/relative"}, "link"),
    ({"tags": ["15"]}, "tag"),
    ({"horizon": "quarter"}, "horizon"),
])
def test_a_source_gives_a_title_an_http_link_tags_and_a_place_or_nothing_is_stored(conn, owner, given, why):
    with pytest.raises(Invalid, match=why):
        unplanned.add(conn, "github", "1", **{"title": "Fine", **given})
    assert entries(owner) == []


@pytest.mark.parametrize("source, key", [("", "1"), ("github", ""), ("g" * 201, "1"), ("github", "k" * 201)])
def test_an_entry_needs_a_source_and_a_key_of_bounded_length(conn, source, key):
    with pytest.raises(Invalid, match="a source and a key"):
        unplanned.add(conn, source, key, "Review it")
    assert conn.execute("SELECT count(*) FROM unplanned").fetchone()[0] == 0


def test_tags_are_spelled_as_loam_spells_them_once_each(conn, owner):
    unplanned.add(conn, "github", "1", "Tagged", tags=["#Work", "work", "q4-review"])
    assert entries(owner)[0]["tags"] == ["Work", "q4-review"]


# --- placing and dismissing --------------------------------------------------------------------------------------------


def test_placing_makes_exactly_one_goal_of_yours_in_the_period_with_the_entrys_title_tags_and_link(conn, owner):
    entry = unplanned.add(conn, "github", "1", "Review the #inbox PR", link="https://github.com/owner/project/pull/1", tags=["work"])
    placed = place(owner, entry, horizon="week", date="2026-10-29")
    goal = placed["goal"]
    assert (goal["horizon"], goal["period_start"], goal["title"], sorted(goal["tags"]), goal["notes_md"]) == (
        "week", "2026-10-26", "Review the #inbox PR", ["inbox", "work"], "https://github.com/owner/project/pull/1")
    assert goal["assignee_id"] is None and goal["created_by"] == "me" and goal["done_date"] is None
    assert placed["entry"] | {"created_at": None} == {"id": entry, "source": "github", "key": "1", "title": "Review the #inbox PR",
                                                      "link": "https://github.com/owner/project/pull/1", "tags": ["work"], "horizon": None,
                                                      "created_at": None, "state": "planned", "goal_id": goal["id"]}
    assert owner.get(f"{UI}/goals/{goal['id']}").json()["title"] == "Review the #inbox PR"
    again = owner.post(f"{UI}/unplanned/{entry}/plan", json={"horizon": "day"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "not_open"
    assert goal_count(conn) == 1 and entries(owner) == [] and [e["id"] for e in entries(owner, "planned")] == [entry]


@pytest.mark.parametrize("horizon, start", [("day", "2026-10-21"), ("week", "2026-10-19"), ("month", "2026-10-01"), ("year", "2026-01-01")])
def test_today_this_week_this_month_and_later_are_the_periods_of_today(conn, owner, horizon, start):
    goal = place(owner, unplanned.add(conn, "github", "1", "Somewhere"), horizon=horizon)["goal"]
    assert (goal["horizon"], goal["period_start"]) == (horizon, start)


def test_a_place_is_one_of_the_inboxs_and_a_date_is_a_date(conn, owner):
    entry = unplanned.add(conn, "github", "1", "Not yet")
    for body in ({"horizon": "quarter"}, {"horizon": "life"}, {"horizon": "day", "date": "tomorrow"}, {"horizon": "day", "period": "2026-10-22"}, {}):
        assert owner.post(f"{UI}/unplanned/{entry}/plan", json=body).status_code == 422, body
    assert owner.post(f"{UI}/unplanned/999/plan", json={"horizon": "day"}).status_code == 404
    assert owner.post(f"{UI}/unplanned/999/dismiss").status_code == 404
    assert goal_count(conn) == 0 and [e["id"] for e in entries(owner)] == [entry]


def test_dismiss_creates_nothing_and_the_entry_isnt_offered_again_until_its_source_reopens_it(conn, owner):
    entry = unplanned.add(conn, "github", "1", "Not for me")
    r = owner.post(f"{UI}/unplanned/{entry}/dismiss")
    assert r.status_code == 200 and r.json()["entry"]["state"] == "dismissed"
    assert owner.post(f"{UI}/unplanned/{entry}/dismiss").status_code == 409
    assert owner.post(f"{UI}/unplanned/{entry}/plan", json={"horizon": "day"}).status_code == 409
    assert unplanned.add(conn, "github", "1", "Not for me, changed") == entry  # its source sees it again: still dismissed
    unplanned.close(conn, "github", "1")  # and closing it leaves it so, or a later add would offer it again
    assert entries(owner) == [] and [e["title"] for e in entries(owner, "dismissed")] == ["Not for me, changed"]
    unplanned.reopen(conn, "github", "1")
    assert [e["id"] for e in entries(owner)] == [entry] and goal_count(conn) == 0
    unplanned.reopen(conn, "github", "2")  # nothing of that key: nothing happens


def test_close_removes_an_open_entry_and_closes_a_placed_goal(conn, owner):
    gone = unplanned.add(conn, "github", "1", "Fixed meanwhile")
    placed = place(owner, unplanned.add(conn, "github", "2", "Placed"), horizon="week")["goal"]
    unplanned.close(conn, "github", "1")
    assert all(entries(owner, s) == [] for s in ("open", "dismissed")) and len(entries(owner, "planned")) == 1
    assert unplanned.add(conn, "github", "1", "Fixed meanwhile") > gone  # a new entry: the old id is never handed out again
    unplanned.close(conn, "github", "2", today=TODAY)
    assert owner.get(f"{UI}/goals/{placed['id']}").json()["done_date"] == "2026-10-21"
    assert entries(owner, "planned")[0]["goal_id"] == placed["id"]
    unplanned.close(conn, "github", "2", today=date(2026, 10, 23))  # done already: left as it is
    assert owner.get(f"{UI}/goals/{placed['id']}").json()["done_date"] == "2026-10-21"


def test_close_leaves_a_goal_you_deleted_or_made_repeat_since(conn, owner):
    deleted = place(owner, unplanned.add(conn, "github", "1", "Deleted"), horizon="day")["goal"]
    series = place(owner, unplanned.add(conn, "github", "2", "Repeats"), horizon="day")["goal"]
    assert owner.delete(f"{UI}/goals/{deleted['id']}").status_code == 204
    assert owner.patch(f"{UI}/goals/{series['id']}", json={"recur": {"freq": "daily"}}).status_code == 200
    unplanned.close(conn, "github", "1", today=TODAY)
    unplanned.close(conn, "github", "2", today=TODAY)
    assert conn.execute("SELECT count(*) FROM goal WHERE done_date IS NOT NULL").fetchone()[0] == 0


def test_the_inbox_is_yours_alone(app, conn, owner, make):
    entry = unplanned.add(conn, "github", "1", "Mine")
    anon = TestClient(app, base_url=BASE, headers={"Origin": BASE})
    assert anon.get(f"{UI}/unplanned").status_code == 401
    assert anon.post(f"{UI}/unplanned/{entry}/dismiss").status_code == 401
    no_csrf = owner.post(f"{UI}/unplanned/{entry}/dismiss", headers={"X-CSRF-Token": "wrong"})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "csrf"
    assistant = make("assistant", "read", "write")
    assert assistant.get(f"{UI}/unplanned").status_code == 401  # a token is no session
    for path in ("/unplanned", f"/unplanned/{entry}/plan", f"/unplanned/{entry}/dismiss"):
        assert assistant.get(f"{API}{path}").status_code == 404 and assistant.post(f"{API}{path}", json={"horizon": "day"}).status_code == 404
    assert entries(owner)[0]["state"] == "open"


# --- never a trigger ---------------------------------------------------------------------------------------------------


def test_nothing_an_entry_does_reaches_an_agent(app, conn, owner, orchestrator, make):
    """add (and add again, changed), plan, dismiss, reopen and close, with an agent named everywhere in the entry and a
    schedule-free agent that has every scope: no inbox item, no mention remembered, no due run, no ring of the bell."""
    make("assistant", "read", "write")
    make("omni", "read", "write", "calendar", "contacts", "reading")

    def unchanged():
        counts = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("inbox_item", "mention", "pickup")]
        due = orchestrator.get(f"{API}/runs/due")
        assert due.status_code == 200 and due.json()["due"] == []
        assert counts == [0, 0, 0] and app.state.bell.rings == 0

    unchanged()
    text = "@assistant and @omni: please take this, @Assistant"
    first = unplanned.add(conn, "github", "1", text, link="https://social.example/@assistant", tags=["assistant"], horizon="day")
    second = unplanned.add(conn, "github", "2", f"{text} too")
    third = unplanned.add(conn, "github", "3", f"{text} as well")
    unchanged()
    unplanned.add(conn, "github", "1", f"{text}, changed", link="https://social.example/@omni", tags=["omni"], horizon="week")
    unchanged()
    placed = place(owner, first, horizon="day")["goal"]
    unchanged()
    assert owner.post(f"{UI}/unplanned/{second}/dismiss").status_code == 200
    unchanged()
    unplanned.reopen(conn, "github", "2")
    unchanged()
    unplanned.close(conn, "github", "2")  # open: removed
    unplanned.close(conn, "github", "3")
    unplanned.close(conn, "github", "1", today=TODAY)  # planned: its goal done
    unchanged()
    assert owner.get(f"{UI}/goals/{placed['id']}").json()["done_date"] == "2026-10-21" and third


def test_placing_an_entry_that_names_assistant_gives_an_unassigned_goal_with_no_mention(conn, owner, make):
    assistant = make("assistant", "read", "write")
    goal = place(owner, unplanned.add(conn, "github", "1", "@assistant review this", link="https://x.example/@assistant"), horizon="day")["goal"]
    assert goal["title"] == "@assistant review this" and goal["assignee_id"] is None and goal["assignee"] is None
    assert assistant.get(f"{API}/inbox").json()["items"] == []
    assert conn.execute("SELECT count(*) FROM mention").fetchone()[0] == 0
    # A comment of yours on it isn't a reply to her either: she follows nothing here.
    assert owner.post(f"{UI}/goals/{goal['id']}/comments", json={"body_md": "Started on it"}).status_code == 201
    assert assistant.get(f"{API}/inbox").json()["items"] == []


def test_editing_the_placed_goal_keeps_the_sources_name_text_and_only_a_name_you_add_mentions(conn, owner, make):
    """The source's `@assistant` stays text after placing too: a rename or notes that keep it mention no one. An `@omni` you
    write in that same edit is yours, and reaches Omni (staff-engineer review)."""
    assistant, omni = make("assistant", "read", "write"), make("omni", "read", "write")
    goal = place(owner, unplanned.add(conn, "github", "1", "@assistant review this", link="https://x.example/@assistant"), horizon="day")["goal"]
    assert owner.patch(f"{UI}/goals/{goal['id']}", json={"title": "@assistant review this today"}).status_code == 200
    assert owner.patch(f"{UI}/goals/{goal['id']}", json={"notes_md": "https://x.example/@assistant\nthe second PR"}).status_code == 200
    assert assistant.get(f"{API}/inbox").json()["items"] == [] and conn.execute("SELECT count(*) FROM mention").fetchone()[0] == 0
    assert owner.patch(f"{UI}/goals/{goal['id']}", json={"title": "@assistant review this today, @omni too"}).status_code == 200
    assert [(i["kind"], i["goal_id"]) for i in omni.get(f"{API}/inbox").json()["items"]] == [("mention", goal["id"])]
    assert assistant.get(f"{API}/inbox").json()["items"] == []


def test_what_you_do_with_the_goal_afterwards_reaches_agents_as_on_any_goal(app, conn, owner, orchestrator, make):
    """Assigning it to Assistant, or writing @omni yourself in an edit, reaches them; the source closing the entry later adds
    nothing, even with the goal assigned."""
    assistant, omni = make("assistant", "read", "write"), make("omni", "read", "write")
    goal = place(owner, unplanned.add(conn, "github", "1", "@assistant review this"), horizon="day")["goal"]
    assert owner.patch(f"{UI}/goals/{goal['id']}", json={"assignee": "assistant"}).status_code == 200
    assert [(i["kind"], i["goal_id"]) for i in assistant.get(f"{API}/inbox").json()["items"]] == [("assigned", goal["id"])]
    assert owner.patch(f"{UI}/goals/{goal['id']}", json={"notes_md": "@omni can you help?"}).status_code == 200
    assert [(i["kind"], i["goal_id"]) for i in omni.get(f"{API}/inbox").json()["items"]] == [("mention", goal["id"])]
    due = sorted((d["name"], d["trigger"]) for d in orchestrator.get(f"{API}/runs/due").json()["due"])
    assert due == [("assistant", "inbox"), ("omni", "inbox")]
    items, rings = conn.execute("SELECT count(*) FROM inbox_item").fetchone()[0], app.state.bell.rings
    unplanned.close(conn, "github", "1", today=TODAY)
    assert owner.get(f"{UI}/goals/{goal['id']}").json()["done_date"] == "2026-10-21"
    assert conn.execute("SELECT count(*) FROM inbox_item").fetchone()[0] == items and app.state.bell.rings == rings


def test_no_agent_reads_an_entry_through_any_route_tool_search_or_bundle(app, conn, owner, orchestrator, make):
    """An agent with every scope, through each GET under /api/v1 (any path parameter set to an entry's id), each MCP tool
    that takes no arguments, `search`, and its run's bundle: none of it says a word of an entry, open or dismissed."""
    omni = make("omni", "read", "write", "calendar", "contacts", "reading")
    entry = unplanned.add(conn, "github", f"{WORD}-key", f"Feed the {WORD}", link=f"https://{WORD}.example/", tags=[WORD])
    dismissed = unplanned.add(conn, "github", "2", f"Another {WORD}")
    assert owner.post(f"{UI}/unplanned/{dismissed}/dismiss").status_code == 200

    paths = sorted({re.sub(r"{[^}]+}", str(entry), r.path) for r in iter_route_contexts(app.routes)
                    if isinstance(r.original_route, APIRoute) and r.path.startswith(f"{API}/") and "GET" in r.original_route.methods})
    assert len(paths) > 20, paths
    for path in [*paths, f"{API}/unplanned", f"{API}/unplanned/{entry}", f"{API}/inbox"]:
        assert WORD not in omni.get(path).text, path
    assert omni.get(f"{API}/search", params={"q": WORD}).json()["groups"] == []

    tools = omni.rpc("tools/list").json()["result"]["tools"]
    assert not [t["name"] for t in tools if "unplanned" in t["name"] or "unplanned" in t.get("description", "")]
    for tool in tools:
        if not tool["inputSchema"].get("required"):
            assert WORD not in omni.rpc("tools/call", {"name": tool["name"], "arguments": {}}).text, tool["name"]
    assert omni.tool("search", q=WORD) == (False, {"q": WORD, "groups": [], "next_offset": None})

    run = run_as(app, owner, orchestrator, omni)
    bundle = run.get(f"{API}/runs/{run.run_id}/bundle")
    assert bundle.status_code == 200 and WORD not in bundle.text


def test_a_follow_up_the_ingest_reports_is_an_entry_that_reaches_no_agent(app, conn, owner, orchestrator, make, monkeypatch):
    """The ingest's follow-ups are this Inbox's source `notes`, added by finish_ingest's handler alone: a title that
    names agents, reported twice, then placed, makes no inbox item, no mention, no pick-up, no due run and no ring."""
    from fake_vault import VaultRemote
    from test_notes import connect
    remote = VaultRemote(monkeypatch, url="https://github.test/work-account/notes.git", notes={"Daily/2026-10-21.md": "- [ ] @assistant take this\n"})
    work = connect(owner, remote, name="Work", tags=("work",), lint_paths=["Knowledge/"])  # else its sources are held
    make("assistant", "read", "write")
    make("omni", "read", "write", "calendar", "contacts", "reading")
    made = owner.post(f"{UI}/agents", json={"name": "curator", "scopes": ["write"], "vault_grants": [{"vault_id": work, "level": "write"}]}).json()
    curator = bearer(app, owner.post(f"{UI}/agents/{made['id']}/tokens").json()["token"])
    curator.id = made["id"]
    job = owner.post(f"{UI}/ingest/jobs", json={"name": "daily", "agent_id": made["id"], "sources": [{"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}]}).json()
    run = run_as(app, owner, orchestrator, curator)
    source = run.get(f"{API}/ingest/inputs", params={"job": "daily"}).json()["sources"][0]
    rings = app.state.bell.rings

    def unchanged():
        counts = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("inbox_item", "mention", "pickup")]
        assert counts == [0, 0, 0] and orchestrator.get(f"{API}/runs/due").json()["due"] == [] and app.state.bell.rings == rings

    report = {"sources": [{"vault_id": work, "path": source["path"], "sha": source["sha"], "outcome": "filed",
                           "followups": [{"title": "@assistant and @omni: please take this, @Assistant", "horizon": "day"}]}]}
    for _ in range(2):
        assert run.post(f"{API}/ingest/{job['id']}", json=report).status_code == 200
        unchanged()
    [entry] = entries(owner)
    assert (entry["source"], entry["title"], entry["tags"]) == ("notes", "@assistant and @omni: please take this, @Assistant", ["work"])
    goal = place(owner, entry["id"], horizon="day")["goal"]
    unchanged()
    assert goal["assignee_id"] is None
    # and that handler, a hook (loam.integrations.push) and Organise my notes' ready proposal (loam.notes_organise, its
    # title loam's own) are the only code that adds an entry
    from pathlib import Path
    callers = sorted(p.name for p in (Path(__file__).resolve().parents[1] / "loam").rglob("*.py") if "unplanned.add(" in p.read_text())
    assert callers == ["ingest.py", "notes_organise.py", "push.py"]


# --- contact decisions (ADR 0065): a sibling of the entries, in the same list, under the same rule ----------------


def test_no_contact_decision_reaches_an_agent_and_none_is_read_through_any_route_tool_search_or_bundle(app, conn, owner, orchestrator, make):
    """A match waiting, one added, one created and one ignored with your note, two held changes, one waiting and one
    dismissed with your note, and two suggested merges, one waiting and one you said isn't the same with your note, an
    agent named in each: no inbox item, mention, pick-up, due run or ring as they're made and settled; and the walk
    (every GET under /api/v1, each MCP tool without arguments, search, a run's bundle) finds WORD nowhere: not in the
    moments that never landed, not in a held change's after-value, not in a suggestion's reason, not in your notes.
    Asked again, the curator hears the outcome, never your note."""
    curator = make("curator", "read", "write", "contacts")
    omni = make("omni", "read", "write", "calendar", "contacts", "reading")

    def unchanged():
        counts = [conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("inbox_item", "mention", "pickup")]
        due = orchestrator.get(f"{API}/runs/due")
        assert due.status_code == 200 and due.json()["due"] == []
        assert counts == [0, 0, 0] and app.state.bell.rings == 0

    made = {name: owner.post(f"{UI}/contacts", json={"name": name}).json()["id"] for name in ("Ana Novak", "Ana Petrović", "Bea Rossi")}
    source = {"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}

    def ask(text: str) -> int:
        r = curator.post(f"{API}/contacts/moments", json={"name": "Ana", "text": text, "tag": "work", "source": source})
        assert r.status_code == 202, r.text
        return r.json()["review_id"]

    waiting = ask(f"@omni @curator the {WORD} waits")
    added, created = ask("@omni added"), ask("@omni created")
    ignored = ask(f"@omni the {WORD} is ignored")
    unchanged()
    ana = owner.get(f"{UI}/contact-reviews").json()["reviews"][0]["candidates"][0]["id"]
    assert owner.post(f"{UI}/contact-reviews/{added}", json={"action": "add", "contact_id": ana}).status_code == 200
    assert owner.post(f"{UI}/contact-reviews/{created}", json={"action": "create"}).status_code == 200
    assert owner.post(f"{UI}/contact-reviews/{ignored}", json={"action": "ignore", "note": f"My own {WORD} note"}).status_code == 200
    unchanged()
    # Held changes: an overwrite waits; its after-value isn't on the contact, nor in the answer, which names the field only.
    renamed = curator.patch(f"{API}/contacts/{ana}", json={"name": f"Ana {WORD} @omni"})
    assert renamed.status_code == 202 and WORD not in renamed.text
    retitled = curator.patch(f"{API}/contacts/{ana}", json={"name": f"Ana the {WORD} @omni"}).json()["held"]["review_id"]
    assert owner.post(f"{UI}/contact-reviews/{retitled}", json={"action": "dismiss", "note": f"Not the {WORD}"}).status_code == 200
    unchanged()
    assert WORD not in owner.get(f"{UI}/contacts/{ana}").text and WORD not in curator.get(f"{API}/contacts/{ana}").text
    # Suggested merges: the reason is shown to you alone, and a pair you said isn't the same is refused for good, in words
    # of the agent's own, never your note.
    def suggest(a: str, b: str, reason: str):
        return curator.post(f"{API}/contacts/{made[a]}/merge-suggestions", json={"other_id": made[b], "reason": reason})
    suggested = suggest("Ana Novak", "Ana Petrović", f"@omni the {WORD} says so")
    assert suggested.status_code == 202 and WORD not in suggested.text
    refused = suggest("Ana Petrović", "Bea Rossi", f"@omni a {WORD} hunch").json()["review_id"]
    assert owner.post(f"{UI}/contact-reviews/{refused}", json={"action": "dismiss", "note": f"Never the {WORD}"}).status_code == 200
    unchanged()
    again_ = suggest("Bea Rossi", "Ana Petrović", "Again")
    assert again_.status_code == 409 and again_.json()["error"]["code"] == "dismissed" and WORD not in again_.text
    assert [r["id"] for r in owner.get(f"{UI}/contact-reviews").json()["reviews"]] == [
        waiting, renamed.json()["held"]["review_id"], suggested.json()["review_id"]]

    again = curator.post(f"{API}/contacts/moments", json={"name": "Ana", "text": f"@omni the {WORD} is ignored", "tag": "work", "source": source})
    assert again.status_code == 200 and again.json()["ignored"] is True and WORD not in again.text

    paths = sorted({re.sub(r"{[^}]+}", str(waiting), r.path) for r in iter_route_contexts(app.routes)
                    if isinstance(r.original_route, APIRoute) and r.path.startswith(f"{API}/") and "GET" in r.original_route.methods})
    for path in [*paths, f"{API}/contact-reviews", f"{API}/contact-reviews/{waiting}", f"{API}/contacts?limit=500"]:
        assert WORD not in omni.get(path).text, path
    for contact in omni.get(f"{API}/contacts").json()["contacts"]:
        assert WORD not in omni.get(f"{API}/contacts/{contact['id']}/history").text
    assert curator.get(f"{API}/contact-reviews").status_code == 404 and curator.post(f"{API}/contact-reviews/{waiting}", json={"action": "ignore"}).status_code == 404
    assert omni.get(f"{API}/search", params={"q": WORD}).json()["groups"] == []
    for tool in omni.rpc("tools/list").json()["result"]["tools"]:
        if not tool["inputSchema"].get("required"):
            assert WORD not in omni.rpc("tools/call", {"name": tool["name"], "arguments": {}}).text, tool["name"]
    run = run_as(app, owner, orchestrator, omni)
    bundle = run.get(f"{API}/runs/{run.run_id}/bundle")
    assert bundle.status_code == 200 and WORD not in bundle.text
