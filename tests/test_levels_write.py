"""ADR 0066's write rule at each gate: a run writes and sends only to destinations at
its level or above. One boundary per row of the ADR's gate table: at its level it writes, a higher run doesn't (`403
level`, or the row's own refusal). Rows whose routes other files test in full say where; this file holds the boundary
those don't: the ranks themselves, calendar writes, loam's own sources, reaching agents, and marks.

- Note writes: tests/test_notes_restricted.py (each way in, the log, at the commit), and the private run below.
- Messages: tests/test_gateway.py (`decide`, each connector, approval by the draft's level).
- GitHub act and read: tests/test_github_act.py, test_github_issues_labels.py, test_github_reviews.py, test_github_read.py.
- Goal content: tests/test_isolation.py (a restricted run writes it, a private one doesn't), tests/test_goal_writes.py.
- Chat: tests/test_chat.py, tests/test_chat_items.py (a conversation's level and who may be addressed in it).
- Memory: tests/test_memory.py (marks, recall's cap and raise, ask's level).
- Export: tests/test_restricted_items.py."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from test_caldav import cal, remote  # noqa: F401  (fixtures)
from test_event_mentions import new_event
from test_mcp import API, goal, make, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_runs import conn  # noqa: F401  (fixture)
from loam import agents, db, levels
from loam.http import ApiError

INT = "/ui/api/integrations"


def at(conn, run, rank: int) -> None:
    """The run handed something at `rank` (a private note, say): raised there until it ends."""
    agents.taint(conn, run.run_id, rank, "a note at that level")


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


# --- the rule: ranks -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("dest", levels.LEVELS)
@pytest.mark.parametrize("run_at", range(len(levels.LEVELS)))
def test_a_run_writes_at_its_level_and_above_and_is_refused_below(app, owner, make, orchestrator, conn, run_at, dest):
    writer = make("writer", "write")
    run = run_as(app, owner, orchestrator, writer)
    at(conn, run, run_at)
    refused = agents.level_refused(conn, writer.id, "the destination", dest)
    assert (refused is None) == (run_at <= levels.rank(dest))
    if refused is not None:
        mine = levels.LEVELS[run_at]
        assert (refused.status, refused.code) == (403, "level")
        assert refused.message == (f"writer read a note at that level, so it writes only to {mine} destinations"
                                   f"{' or above' if mine != 'private' else ''}, and the destination is {dest}. Nothing was written")
    assert agents.level_refused(conn, agents.OWNER_ID, "the destination", "standard") is None  # you never are


# --- calendar writes (new in this pull request) ----------------------------------------------------------------------------


def test_calendar_writes_go_only_to_a_calendar_at_the_runs_level_or_above(app, owner, make, orchestrator, conn, cal):
    planner = make("planner", "read", "calendar", "write")  # all goals: restricted; a calendar starts restricted
    calendar = cal["source"]["id"]
    run = run_as(app, owner, orchestrator, planner)
    made = new_event(run, calendar, path=f"{API}/events")  # at its level
    at(conn, run, 2)
    for r in (run.post(f"{API}/events", json={"source_id": calendar, "title": "Q4", "start": "2026-10-21T15:00:00+02:00"}),
              run.patch(f"{API}/events/{made['id']}", json={"description": "the private note's"}),
              run.delete(f"{API}/events/{made['id']}")):
        assert error(r) == (403, "level"), r.text
        assert f"the calendar {cal['source']['name']} is restricted. Nothing was written" in r.json()["error"]["message"]
    raised = owner.patch(f"{INT}/{cal['id']}/sources/{calendar}", json={"level": "private", "code": owner.code()})
    assert raised.status_code == 200, raised.text
    up = run.post(f"{API}/events", json={"source_id": calendar, "title": "Q4", "description": "the private note's", "start": "2026-10-21T15:00:00+02:00"})
    assert up.status_code == 201 and set(up.json()) == {"id", "modified_at"}  # private, above: written up; above its clearance, its id alone
    assert run.patch(f"{API}/events/{made['id']}", json={"description": "x"}).status_code == 404  # a change answers the event: a read


def test_all_goals_reads_every_calendar_so_a_private_one_counts_in_its_reach_and_its_clearance_and_a_run_never_sees_it(
        app, owner, make, orchestrator, conn, cal):
    """The review: `read` reads every visible calendar's events, so a calendar raised to `private` needs an agent with
    `read` cleared for it (agents.needs). Until it is, the calendar is dormant: out of its reach (agents.reach), and a
    run is never shown its events, by list, by id or through search, nor raised by them (ADR 0066, part 1's fourth PR)."""
    reader = make("reader", "read", "write")  # restricted: your goals, and the calendar as every new one starts
    name = cal["source"]["name"]
    event = new_event(owner, cal["source"]["id"], path="/ui/api/events", title="Board offsite")
    assert agents.level_of(conn, reader.id) == (1, "all goals")
    raised = owner.patch(f"{INT}/{cal['id']}/sources/{cal['source']['id']}", json={"level": "private", "code": owner.code()})
    assert raised.status_code == 200, raised.text
    assert agents.level_of(conn, reader.id) == (1, "all goals")  # dormant: above its clearance, it reads nothing there
    assert (f"{name}, a calendar", "private") in agents.needs(conn, agents.get(conn, reader.id), reader.id)
    refused = owner.patch(f"/ui/api/agents/{reader.id}", json={"description": "Reads the week"})
    assert refused.status_code == 422 and "private, above reader" in refused.text  # its clearance doesn't reach it
    run = run_as(app, owner, orchestrator, reader)
    listed = run.get(f"{API}/events", params={"from": "2026-10-19", "to": "2026-10-26"})
    assert listed.status_code == 200 and listed.json()["events"] == []
    assert run.get(f"{API}/events/{event['id']}").status_code == 404
    assert not [g for g in run.get(f"{API}/search", params={"q": "offsite"}).json()["groups"] if g["kind"] == "event"]
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] <= 1  # never raised to it
    reach = owner.get("/ui/api/levels/reach").json()
    assert {"name": name, "level": "private"} in reach["calendars"] and reach["profile_held"] is False


# --- loam's own sources besides goals --------------------------------------------------------------------------------------


def test_contact_writes_go_only_where_your_contacts_are_at_the_runs_level(app, owner, make, orchestrator, conn):
    keeper = make("keeper", "read", "contacts", "write")  # contacts start private: so is it
    run = run_as(app, owner, orchestrator, keeper)
    assert run.post(f"{API}/contacts", json={"name": "Ana Example"}).status_code == 201  # at its level
    lowered = owner.patch("/ui/api/levels", json={"contacts": "restricted", "code": owner.code()})
    assert lowered.status_code == 200, lowered.text
    refused = run.post(f"{API}/contacts", json={"name": "Ben Example"})  # the run read them private: it stays there
    assert error(refused) == (403, "level") and "your contacts is restricted" in refused.json()["error"]["message"]
    assert run.get(f"{API}/contacts").status_code == 200  # reading is never refused here
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    assert run_as(app, owner, orchestrator, keeper).post(f"{API}/contacts", json={"name": "Ben Example"}).status_code == 201  # restricted now


def test_desk_writes_go_only_where_your_library_is_at_the_runs_level(app, owner, make, orchestrator, conn):
    editor = make("editor", "reading", "write")  # your library starts restricted: so is it
    run = run_as(app, owner, orchestrator, editor)
    write, read = (SimpleNamespace(method=m, state=SimpleNamespace(principal=editor.id)) for m in ("POST", "GET"))
    agents.check_own_write(conn, write, "reading")  # at its level
    at(conn, run, 2)
    with pytest.raises(ApiError) as refused:
        agents.check_own_write(conn, write, "reading")
    assert (refused.value.status, refused.value.code) == (403, "level") and "your reading is restricted" in refused.value.message
    agents.check_own_write(conn, read, "reading")  # a read never is


# --- reaching agents -------------------------------------------------------------------------------------------------------


def test_an_agent_reaches_only_agents_cleared_for_the_level_it_acts_at(app, owner, make, orchestrator, conn):
    actor, plain, cleared = make("actor", "write"), make("plain", "write"), make("cleared", "read", "write")  # standard, restricted
    run = run_as(app, owner, orchestrator, actor)
    agents.check_delegation(conn, actor.id, plain.id)  # standard reaches standard
    at(conn, run, 1)
    agents.check_delegation(conn, actor.id, cleared.id)  # cleared for restricted: at its level
    with pytest.raises(ApiError) as refused:
        agents.check_delegation(conn, actor.id, plain.id)
    assert refused.value.code == "delegation" and "only agents cleared for restricted, and plain is cleared for standard" in refused.value.message
    at(conn, run, 2)
    with pytest.raises(ApiError):
        agents.check_delegation(conn, actor.id, cleared.id)


# --- marks: what a run writes into loam's own data -------------------------------------------------------------------------


def test_a_comment_carries_its_runs_level_and_reaches_no_run_cleared_below_it(app, owner, make, orchestrator, conn):
    writer, reader = make("writer", "read", "write"), make("reader", "assigned", "write")
    g = goal(owner, title="Plans", assignee_id=reader.id)
    clear = lambda level: owner.patch(f"/ui/api/agents/{reader.id}", json={"clearance": level, "code": owner.code()})  # noqa: E731
    assert clear("private").status_code == 200  # the comment reaches reader, its assignee: cleared for it (check_delegation)
    run = run_as(app, owner, orchestrator, writer)
    at(conn, run, 2)
    said = run.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "From a private note"})
    assert said.status_code == 201 and said.json()["level"] == "private", said.text  # never refused for its level: marked
    for clearance, handed in (("restricted", False), ("private", True)):
        assert clear(clearance).status_code == 200
        theirs = run_as(app, owner, orchestrator, reader)
        thread = theirs.get(f"{API}/goals/{g['id']}/comments").json()["comments"]
        assert (said.json()["id"] in [c["id"] for c in thread]) is handed, clearance
        # the open item that names its goal leads the mark in (agents.led): the run starts there, handed the comment or not
        assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (theirs.run_id,)).fetchone()[0] == 2
        theirs.post(f"{API}/runs/{theirs.run_id}/end", json={"status": "ok"})


# --- migration 130: marks become levels -------------------------------------------------------------------------------------


MARKED = ("agent_run", "inbox_item", "comment", "pickup", "conversation", "memory", "memory_message", "memory_episode", "outbox")


def test_migration_130_turns_every_mark_into_a_level_and_keeps_each_row_its_keys_and_checks(tmp_path):
    """The owner's answer of 2026-12-01: an old restricted mark and a run in progress are `restricted` (rank 1), every
    other row `standard`. No table is rebuilt (each mark's CHECK is its column's own), so ids, foreign keys and the other
    CHECKs stay; `isolated_on` goes, and the one index on a mark is made again on the level."""
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=129) == 129
        c.execute("INSERT INTO agent (id, name, can_read, can_write, created_at, modified_at) VALUES (1, 'assistant', 1, 1, 'x', 'x')")
        c.execute("INSERT INTO integration (id, kind, name, permission, created_at, modified_at) VALUES (4, 'vault', 'Notes', 'read', 'x', 'x')")
        for status, marked, x in (("running", 0, None), ("ok", 1, 4), ("ok", 0, None)):
            c.execute("INSERT INTO agent_run (agent_id, version, trigger, status, started_at, expires_at, restricted, isolated_on)"
                      " VALUES (1, 1, 'manual', ?, 'x', 'x', ?, ?)", (status, marked, x))
        for marked in (1, 0):
            c.execute("INSERT INTO inbox_item (agent_id, kind, goal_id, author_id, chain_depth, created_at, restricted)"
                      " VALUES (1, 'mention', 'G', 1, 1, 'x', ?)", (marked,))
            c.execute("INSERT INTO comment (id, goal_id, body_md, created_at, author_id, restricted, run_id) VALUES (?, 'G', 'b', 'x', 1, ?, 2)",
                      (f"C{marked}", marked))
            c.execute("INSERT INTO pickup (goal_id, agent_id, author_id, chain_depth, created_at, restricted) VALUES (?, 1, 1, 1, 'x', ?)",
                      (f"P{marked}", marked))
            c.execute("INSERT INTO conversation (id, agent_id, title, restricted, created_at, updated_at) VALUES (?, 1, 't', ?, 'x', 'x')",
                      (f"V{marked}", marked))
            c.execute("INSERT INTO memory (agent_id, conclusion_id, source, restricted, created_at) VALUES (1, ?, 'agent', ?, 'x')",
                      (f"con-{marked}", marked))
            c.execute("INSERT INTO memory_message (ref, session, source, restricted, created_at, kept_at) VALUES (?, 's', 'comment', ?, 'x', 'x')",
                      (f"comment:{marked}", marked))
            c.execute("INSERT INTO memory_episode (run_id, agent_id, restricted, kept_at) VALUES (?, 1, ?, 'x')", (2 - marked, marked))
            c.execute("INSERT INTO outbox (agent_id, account_id, recipients_json, body, content_hash, reason, created_at, restricted, isolated_on)"
                      " VALUES (1, 4, '[]', 'b', 'h', 'r', 'x', ?, ?)", (marked, 4 if marked else None))
        c.commit()
        ids = {t: [r[0] for r in c.execute(f"SELECT rowid FROM {t} ORDER BY rowid")] for t in MARKED}
        assert db.migrate(c) >= 130
        assert [tuple(r) for r in c.execute("SELECT status, level, level_why FROM agent_run ORDER BY id")] == [
            ("running", 1, "data read before levels"), ("ok", 1, "data read before levels"), ("ok", 0, None)]
        for t in MARKED[1:]:
            assert sorted(r[0] for r in c.execute(f"SELECT level FROM {t}")) == [0, 1], t
        for t in MARKED:
            assert [r[0] for r in c.execute(f"SELECT rowid FROM {t} ORDER BY rowid")] == ids[t], t  # every row, its own id
            columns = {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
            assert "level" in columns and not columns & {"restricted", "isolated_on"}, t
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(f"UPDATE {t} SET level = 3")  # the level's own CHECK
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE agent_run SET status = 'gone'")  # the others stay
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT sql FROM sqlite_master WHERE name = 'memory_message_session'").fetchone()[0].endswith("WHERE level > 0")
