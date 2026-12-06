"""Rules that mark mail and calendar events #private (loam.private_rules, ADR 0066's amendment).

A message in a folder, label or channel with a rule (and every copy of it, by its Message-ID), and an event in a calendar
with a rule or with a rule's keyword in its title, is `private`: hidden from every run below `private` at the one choke
point of each (loam.inbound, loam.integrations.api's `_within`), left out of a list for a run not yet at `private`,
and handed by its id, raising the run. The route walks call every agent GET route, and the writes that take an event's
or a message's id, for a run of an agent cleared `restricted` and a run whose task's ceiling is `restricted`. Adding a
rule is free; removing one, or narrowing it, takes a fresh code. Every name here is made up."""

import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from fake_channel import FakeChannel
from test_caldav import cal, on_server, remote  # noqa: F401  (fixtures)
from test_ceilings import agent, error, level, task_with_ceiling
from test_feeds import SAT, TZ, add, events, feed, fernet  # noqa: F401  (fixture: fernet)
from test_feeds import conn as feed_conn  # noqa: F401  (fixture)
from test_gateway import ME, allow, grant
from test_inbound import fake, message, ready  # noqa: F401  (fixture: fake)
from test_inbound import sync as sync_channel
from test_mcp import API, goal, orchestrator, run_as  # noqa: F401  (fixture: orchestrator)
from test_runs import conn  # noqa: F401  (fixture)
from loam import agents, db, feeds, gateway, inbound, inbox, private_rules, tokens

UI, RULES = "/ui/api", "/ui/api/private-rules"
SUBJECT, TITLE, SNIPPET = "Zebra clinic results", "Zebra clinic check-up", "the referral letter"
LEAKS = (SUBJECT, TITLE, SNIPPET)  # the #private message's subject and text, and the #private event's title


def rule(owner, **body) -> dict:
    r = owner.post(RULES, json=body)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def mail(app, owner) -> dict:
    """Your mailbox (restricted), with Follow-up ruled #private: a message filed there, its copy in the Inbox (one
    Message-ID, as a Gmail label shows it), and an ordinary one beside them."""
    allow(owner, agents.OWNER_ID, ME)
    acct = ready(app, owner, "Home mail", "yours", level="restricted")
    folders = {r["name"]: r["id"] for r in owner.get(f"{UI}/accounts/{acct}").json()["resources"]}
    made = rule(owner, kind="mail", source_id=folders["Follow-up"])
    message("z1", "clinic@x.org", SUBJECT, f"Please bring {SNIPPET}.", resource="follow-up", message_id="<zebra@x.org>")
    message("z2", "clinic@x.org", SUBJECT, f"Please bring {SNIPPET}.", resource="inbox", message_id="<zebra@x.org>")
    message("o1", "ana@x.org", "Offsite agenda", "Room booked.", resource="inbox")
    sync_channel(app, acct)
    shown = {(m["resource"], m["content"]["subject"]): m for m in owner.get(f"{UI}/accounts/{acct}/messages").json()["messages"]}
    assert shown[("Follow-up", SUBJECT)]["private"] and shown[("Inbox", SUBJECT)]["private"]  # the copy too
    assert not shown[("Inbox", "Offsite agenda")]["private"]
    return {"account": acct, "rule": made["id"], "filed": shown[("Follow-up", SUBJECT)]["id"], "copy": shown[("Inbox", SUBJECT)]["id"],
            "plain": shown[("Inbox", "Offsite agenda")]["id"]}


@pytest.fixture
def ruled(owner, cal) -> dict:
    """The Work calendar (restricted), with a rule on the keyword `zebra` (any calendar): an event that has it in its
    title, one beside it, and a goal linked to it."""
    made = rule(owner, kind="event", keyword="zebra")
    at = {"start": "2026-10-21T09:00:00+02:00", "end": "2026-10-21T10:00:00+02:00"}
    secret = owner.post(f"{UI}/events", json={"source_id": cal["source"]["id"], "title": TITLE, **at}).json()
    plain = owner.post(f"{UI}/events", json={"source_id": cal["source"]["id"], "title": "Q4 planning", "start": "2026-10-21T15:00:00+02:00",
                                             "end": "2026-10-21T16:00:00+02:00"}).json()
    linked = goal(owner, title="Prepare questions", start_time="09:00", end_time="10:00", date="2026-10-21")
    assert owner.post(f"{UI}/events/{secret['id']}/links", json={"goal_id": linked["id"]}).status_code == 201
    return {"rule": made["id"], "event": secret["id"], "plain": plain["id"], "goal": linked["id"]}


def reader(app, owner, mail, name: str, *scopes: str):
    """An agent reading your mailbox and your goals and calendars."""
    a = agent(app, owner, name, "read", "write", "calendar", *scopes)
    assert grant(owner, a, {"account_id": mail["account"], "level": "read"}).status_code == 200
    return a


def walk(run, ids: dict, leaks: tuple[str, ...] = LEAKS, q: str = "Zebra clinic") -> list[str]:
    """Every GET route an agent's run reaches (loam.tokens.READS), its ids the #private items' (by the route's own
    names, `message_id` once for each of `filed` and `copy`; any other `1`), with a window and a search that would hold
    them: the paths whose answer names any of `leaks`."""
    query = {"from": "2026-10-19", "to": "2026-10-26", "q": q, "since": "0"}
    leaked = []
    for message_id in {ids.get("filed"), ids.get("copy")}:
        named = {"message_id": message_id, "item_id": ids.get("event"), "run_id": run.run_id, "vault_id": ids.get("vault_id"),
                 "path": ids.get("path")}
        for (method, path) in sorted(tokens.READS):
            if method != "GET":
                continue
            url = re.sub(r"\{(\w+)(:path)?\}", lambda m: str(named.get(m[1]) or 1), path)
            r = run.get(f"{API}{url}", params=query)
            if any(leak in r.text for leak in leaks):
                leaked.append(f"{path}: {r.status_code} {r.text[:200]}")
    return leaked


def write_walk(run, ids: dict) -> list[str]:
    """Every write that takes the #private event's or message's id: each must be 404, or refused naming nothing. The
    linked goal's renames, to a title no rule matches and to one that does, go through and leave the event alone
    (`unmarked`); its time change is `409 time_locked`, naming nothing."""
    ev = ids["event"]
    calls = [("PATCH", f"/events/{ev}", {"json": {"title": "x"}}), ("DELETE", f"/events/{ev}", {}),
             ("POST", "/goals", {"json": {"title": "x", "event_id": ev}}),
             ("PATCH", f"/goals/{ids['goal']}", {"json": {"start_time": None}}),  # its time comes from the event: 409, unnamed
             ("PATCH", f"/goals/{ids['goal']}", {"json": {"title": "Prepare"}}),  # would make it match no rule
             ("PATCH", f"/goals/{ids['goal']}", {"json": {"title": "Zebra prep"}}),  # would make it "Busy"
             ("PATCH", f"/goals/{ids['goal']}", {"json": {"start_time": "11:00", "end_time": "12:00"}}),  # an event it isn't handed
             ("POST", "/contacts/moments", {"json": {"name": "Ana Novak", "text": "x", "tag": "people",
                                                     "source": {"kind": "message", "id": ids["filed"]}}})]
    leaked = []
    for method, path, kw in calls:
        r = run.request(method, f"{API}{path}", **kw)
        if (r.status_code < 400 and not path.startswith("/goals/")) or any(leak in r.text for leak in LEAKS):
            leaked.append(f"{method} {path} {kw}: {r.status_code} {r.text[:200]}")
    return leaked


def unmarked(conn, ids: dict) -> str | None:
    """What's wrong with the #private event after the walks: its stored title changed, or it's no longer #private."""
    row = conn.execute("SELECT id, source_id, title FROM item WHERE id = ?", (ids["event"],)).fetchone()
    if row["title"] != TITLE:
        return f"renamed to {row['title']!r}"
    return None if private_rules.events(conn, [row]) == {row["id"]} else "no longer #private"


def test_no_agent_route_names_a_private_message_or_event_to_a_restricted_run(app, owner, orchestrator, conn, mail, ruled):
    walker = reader(app, owner, mail, "walker")  # restricted
    run = run_as(app, owner, orchestrator, walker)
    assert walk(run, mail | ruled) == [] and write_walk(run, mail | ruled) == []
    assert unmarked(conn, ruled) is None
    retimed = run.patch(f"{API}/goals/{ruled['goal']}", json={"start_time": "11:00", "end_time": "12:00"})
    assert error(retimed) == (409, "time_locked") and "its event" in retimed.text
    for path in (f"/messages/{mail['filed']}", f"/messages/{mail['copy']}", f"/events/{ruled['event']}"):
        assert error(run.get(f"{API}{path}")) == (404, "not_found")  # as one that doesn't exist
    listed = run.get(f"{API}/messages").json()["messages"]
    assert [m["content"]["subject"] for m in listed] == ["Offsite agenda"]
    week = run.get(f"{API}/events", params={"from": "2026-10-19", "to": "2026-10-26"}).json()
    titles = [e["title"] for e in week["events"]]
    assert "Q4 planning" in titles and TITLE not in titles and week["total"] == len(titles)  # the total counts what it sees
    assert level(conn, run) == 1


def test_no_agent_route_names_them_to_a_run_whose_ceiling_is_restricted(app, owner, orchestrator, conn, mail, ruled):
    """Cleared `private`, under a task's `restricted` ceiling: as a restricted run; its next run without one reads them
    by their ids, at `private`."""
    keeper = reader(app, owner, mail, "keeper", "contacts")  # private
    task_with_ceiling(owner, keeper, "restricted")
    run = run_as(app, owner, orchestrator, keeper)
    assert walk(run, mail | ruled) == [] and write_walk(run, mail | ruled) == []
    assert unmarked(conn, ruled) is None
    assert level(conn, run) == 1
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{UI}/agents/{keeper.id}/run-now")
    run = run_as(app, owner, orchestrator, keeper)
    assert len(walk(run, mail | ruled)) > 2 and level(conn, run) == 2  # found where it may be read


def test_a_private_cleared_run_isnt_raised_by_lists_and_is_by_an_id_or_a_search(app, owner, orchestrator, conn, mail, ruled):
    keeper = reader(app, owner, mail, "keeper", "contacts")  # private
    run = run_as(app, owner, orchestrator, keeper)
    assert SUBJECT not in run.get(f"{API}/messages").text and SUBJECT not in run.get(f"{API}/conversations").text
    assert TITLE not in run.get(f"{API}/events", params={"from": "2026-10-19", "to": "2026-10-26"}).text
    assert level(conn, run) == 1  # working in the mailbox and the calendar: restricted, as they are
    full = run.get(f"{API}/messages/{mail['copy']}")
    assert full.status_code == 200 and SUBJECT in full.text and level(conn, run) == 2
    why = conn.execute("SELECT level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]
    assert why == "a #private message in Home mail"
    for asked in ({"kind": "events"}, {}):  # a fresh run each: a search hit raises it, an event by its id too
        run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
        owner.post(f"{UI}/agents/{keeper.id}/run-now")
        run = run_as(app, owner, orchestrator, keeper)
        r = run.get(f"{API}/events/{ruled['event']}") if asked else run.get(f"{API}/search", params={"q": "Zebra clinic"})
        assert r.status_code == 200 and (TITLE in r.text or SUBJECT in r.text) and level(conn, run) == 2, r.text


def test_a_private_message_wakes_only_an_agent_cleared_for_it_and_its_item_raises_the_run(app, owner, orchestrator, conn, mail):
    walker = reader(app, owner, mail, "walker")  # restricted
    keeper = reader(app, owner, mail, "keeper", "contacts")  # private
    folders = {r["name"]: r["remote_id"] for r in owner.get(f"{UI}/accounts/{mail['account']}").json()["resources"]}
    message("m1", ME, "Zebra clinic: @walker @keeper book it", verified=True, resource=folders["Follow-up"])
    sync_channel(app, mail["account"])
    items = dict(conn.execute("SELECT agent_id, count(*) FROM inbox_item WHERE message_id IS NOT NULL GROUP BY agent_id").fetchall())
    assert items == {keeper.id: 1}  # nobody below private is woken by it
    run = run_as(app, owner, orchestrator, keeper)
    assert "Zebra clinic" in run.get(f"{API}/inbox").text and level(conn, run) == 2


def test_a_rule_is_free_to_add_or_widen_and_takes_the_code_to_narrow_or_remove(app, owner, conn, cal, mail):
    calendar = cal["source"]["id"]
    made = rule(owner, kind="event", source_id=calendar, keyword="therapy session")
    assert (made["source"], made["keyword"]) == ("Work", "therapy session")
    path = f"{RULES}/{made['id']}"
    assert owner.patch(path, json={"keyword": "Therapy"}).json()["keyword"] == "Therapy"  # matches more: free
    assert owner.patch(path, json={"source_id": None}).json()["source_id"] is None  # every calendar: free
    for narrower in ({"keyword": "therapy session"}, {"source_id": calendar}):
        assert error(owner.patch(path, json=narrower)) == (400, "code_required"), narrower
        assert owner.patch(path, json=narrower | {"code": owner.code()}).status_code == 200
    assert error(owner.delete(path)) == (400, "code_required")
    assert owner.request("DELETE", path, json={"code": owner.code()}).status_code == 204
    assert error(owner.post(RULES, json={"kind": "mail", "source_id": calendar})) == (422, "invalid")  # a calendar is no folder
    assert error(owner.post(RULES, json={"kind": "event"})) == (422, "invalid")  # a rule matches less than everything
    folder = owner.get(RULES).json()["rules"][0]["source_id"]
    assert error(owner.post(RULES, json={"kind": "mail", "source_id": folder})) == (422, "invalid")  # there already
    audited = [r[0] for r in conn.execute("SELECT fields FROM destination_log WHERE fields LIKE 'private_rules.%' ORDER BY id")]
    rid = made["id"]
    assert audited == [f"private_rules.{mail['rule']}", f"private_rules.{rid}", f"private_rules.{rid}.keyword",
                       f"private_rules.{rid}.source_id", f"private_rules.{rid}.keyword", f"private_rules.{rid}.source_id",
                       f"private_rules.{rid}.removed"]


def test_an_agent_has_no_way_to_the_rules(app, owner, mail):
    a = agent(app, owner, "walker", "read", "write")
    assert a.get(RULES).status_code in (401, 403, 404) and a.get(f"{API}/private-rules").status_code == 404


def test_a_time_block_a_rule_matches_says_busy(owner, remote, cal):
    s = cal["source"]
    assert owner.patch(f"/ui/api/integrations/{cal['id']}/sources/{s['id']}", json={"time_block": True}).status_code == 200
    rule(owner, kind="event", keyword="zebra")
    g = goal(owner, title="Zebra clinic", date="2026-10-21", start_time="09:00", end_time="10:00")
    blocked = owner.post(f"{UI}/goals/{g['id']}/block")
    assert blocked.status_code == 201 and blocked.json()["title"] == "Busy", blocked.text
    plain = goal(owner, title="Prepare slides", date="2026-10-21", start_time="11:00", end_time="12:00")
    assert owner.post(f"{UI}/goals/{plain['id']}/block").json()["title"] == "Prepare slides"
    assert owner.patch(f"{UI}/goals/{plain['id']}", json={"title": "Zebra clinic, second visit"}).status_code == 200
    assert "Zebra" not in on_server(remote, "Busy")  # renamed into the rule: "Busy" there too


def test_a_goal_linked_to_a_private_event_is_busy_in_every_shared_feed(feed_conn, fernet):  # noqa: F811
    linked = add(feed_conn, "Zebra clinic #work", start_time="09:00", end_time="10:00", notes_md="Second floor")
    add(feed_conn, "Prepare slides #work", start_time="11:00")
    feed_conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'Cal', 'read', 'x', 'x')")
    feed_conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (last_insert_rowid(), 'r', 'Work')")
    source = feed_conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    feed_conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, 'k', 'event', 'Zebra clinic', 'h', 'x')",
                      (source,))
    feed_conn.execute("INSERT INTO item_goal_link (source_id, remote_key, goal_id, created_at, created_by_id) VALUES (?, 'k', ?, 'x', 0)",
                      (source, linked["id"]))
    feed_conn.execute("INSERT INTO private_rule (kind, source_id, created_at) VALUES ('event', ?, 'x')", (source,))
    row = feed(feed_conn, fernet, detail="full", include_linked=True)
    body = feeds.build(feed_conn, row, SAT, TZ).decode()
    assert sorted(events(feed_conn, row)) == ["Busy", "Prepare slides"] and "Zebra" not in body and "Second floor" not in body


def test_your_words_in_a_private_message_are_kept_at_private_whenever_its_label_comes_in(app, owner, conn, mail):
    """A sync reads the inbox before the label: what memory kept of the inbox copy is raised once the labelled copy
    makes it #private (loam.private_rules.mark_kept)."""
    conn.execute("INSERT INTO memory_message (ref, session, source, message_id, level, created_at, kept_at, text)"
                 " VALUES ('message:fake:<zebra@x.org>', 's', 'message', ?, 1, 'x', 'x', 'Zebra clinic')", (mail["copy"],))
    conn.execute("INSERT INTO memory (agent_id, source, message_id, level, created_at, text) VALUES (1, 'message', ?, 1, 'x', 'Zebra')", (mail["copy"],))
    with db.write(conn):
        private_rules.mark_kept(conn, [mail["filed"]])
    assert conn.execute("SELECT level FROM memory_message").fetchone()[0] == 2 and conn.execute("SELECT level FROM memory").fetchone()[0] == 2
    row = conn.execute("SELECT * FROM item WHERE id = ?", (mail["copy"],)).fetchone()
    acct, source = agents.account(conn, mail["account"]), conn.execute("SELECT * FROM integration_source WHERE id = ?", (row["source_id"],)).fetchone()
    assert inbound.words(acct, source, row, inbound._data(row), private=True)["restricted"] == 2


def test_a_message_without_a_message_id_in_an_account_with_a_rule_is_private(conn, mail):
    """It can't be told apart from one in the ruled folder: fail closed."""
    conn.execute("UPDATE item SET data_json = json_remove(data_json, '$.message_id') WHERE id = ?", (mail["plain"],))
    assert private_rules.messages(conn, [mail["plain"]]) == {mail["plain"]}


def test_the_migration_makes_the_rules_table_with_its_checks(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        c.execute("INSERT INTO private_rule (kind, keyword, created_at) VALUES ('event', 'zebra', 'x')")
        for bad in ("INSERT INTO private_rule (kind, created_at) VALUES ('event', 'x')",  # matches everything
                    "INSERT INTO private_rule (kind, keyword, created_at) VALUES ('mail', 'zebra', 'x')",  # a mail rule is a folder
                    "INSERT INTO private_rule (kind, keyword, created_at) VALUES ('note', 'zebra', 'x')",
                    "INSERT INTO private_rule (kind, keyword, created_at) VALUES ('event', '  ', 'x')"):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(bad)


def test_your_rename_of_a_goal_linked_to_a_private_event_leaves_its_name_and_your_retime_moves_it(owner, conn, ruled):
    for title in ("Prepare answers", "Zebra prep"):
        r = owner.patch(f"{UI}/goals/{ruled['goal']}", json={"title": title})
        assert r.status_code == 200 and r.json()["title"] == title, r.text
        assert unmarked(conn, ruled) is None
    r = owner.patch(f"{UI}/goals/{ruled['goal']}", json={"start_time": "11:00", "end_time": "12:00"})
    assert r.status_code == 200, r.text
    moved = conn.execute("SELECT starts_at FROM item WHERE id = ?", (ruled["event"],)).fetchone()[0]
    assert moved.startswith("2026-10-21T09:00") and unmarked(conn, ruled) is None  # 11:00 in Zurich


def test_the_purge_keeps_a_ruled_message_while_its_inbox_copy_is_there(app, owner, conn, mail):
    """The labelled copy is what marks the inbox one: purged first, it would leave the copy shown to every agent."""
    later = datetime.now(UTC) + timedelta(days=31)
    with db.write(conn):  # the inbox copy came in later: its 30 days aren't over
        conn.execute("UPDATE item SET fetched_at = ? WHERE id = ?", ((later - timedelta(days=20)).isoformat(), mail["copy"]))
    gateway.purge(conn, later)
    there = {r[0] for r in conn.execute("SELECT id FROM item WHERE item_type = 'message'")}
    assert there == {mail["filed"], mail["copy"]} and private_rules.messages(conn, [mail["copy"]]) == {mail["copy"]}

    keeper = reader(app, owner, mail, "keeper", "contacts")  # private: it may pin the copy to a contact, which keeps it
    moment = {"name": "Ana Novak", "text": "Clinic", "tag": "personal", "source": {"kind": "message", "id": mail["copy"]}}
    pinned = keeper.post(f"{API}/contacts/moments", json=moment)
    assert pinned.status_code == 201, pinned.text
    gateway.purge(conn, later + timedelta(days=30))
    there = {r[0] for r in conn.execute("SELECT id FROM item WHERE item_type = 'message'")}
    assert there == {mail["filed"], mail["copy"]} and private_rules.messages(conn, [mail["copy"]]) == {mail["copy"]}

    with db.write(conn):
        conn.execute("DELETE FROM contact_entry")
    gateway.purge(conn, later + timedelta(days=30))  # with the last unruled copy, in one purge
    assert conn.execute("SELECT count(*) FROM item WHERE item_type = 'message'").fetchone()[0] == 0


def test_an_inbox_item_on_a_private_message_stays_hidden_once_the_message_is_purged(app, owner, conn, mail):
    """The inbox copy wakes a restricted agent before its labelled copy comes in; once it does, the item is stored at
    `private`, so the purge doesn't hand it back at the agent's clearance."""
    walker = reader(app, owner, mail, "walker")  # restricted
    message("v1", ME, "Zebra visa @walker", verified=True, resource="inbox", message_id="<visa@x.org>")
    sync_channel(app, mail["account"])
    assert "Zebra visa" in walker.get(f"{API}/inbox").text  # not #private yet
    message("v2", ME, "Zebra visa @walker", verified=True, resource="follow-up", message_id="<visa@x.org>")
    sync_channel(app, mail["account"])
    assert conn.execute("SELECT level FROM inbox_item WHERE agent_id = ?", (walker.id,)).fetchone()[0] == 2
    assert "Zebra visa" not in walker.get(f"{API}/inbox").text
    gateway.purge(conn, datetime.now(UTC) + timedelta(days=31))
    assert conn.execute("SELECT count(*) FROM item WHERE item_type = 'message'").fetchone()[0] == 0
    assert "Zebra visa" not in walker.get(f"{API}/inbox").text


def test_a_new_rule_raises_the_inbox_items_it_matches(app, owner, conn, mail):
    walker = reader(app, owner, mail, "walker")
    with db.write(conn):
        inbox.message_arrived(conn, walker.id, "mention", mail["plain"], "Offsite agenda", "2026-10-21T09:00:00Z")
    assert "Offsite agenda" in walker.get(f"{API}/inbox").text
    folders = {r["name"]: r["id"] for r in owner.get(f"{UI}/accounts/{mail['account']}").json()["resources"]}
    rule(owner, kind="mail", source_id=folders["Inbox"])
    assert conn.execute("SELECT level FROM inbox_item WHERE agent_id = ?", (walker.id,)).fetchone()[0] == 2
    gateway.purge(conn, datetime.now(UTC) + timedelta(days=31))
    assert "Offsite agenda" not in walker.get(f"{API}/inbox").text


def test_an_event_mention_on_a_private_event_stays_hidden_once_the_event_is_gone(app, owner, conn, mail, ruled):
    walker = reader(app, owner, mail, "walker")
    row = conn.execute("SELECT source_id, json_extract(data_json, '$.uid') FROM item WHERE id = ?", (ruled["event"],)).fetchone()
    inbox.event_written(conn, agents.OWNER_ID, 0, row[0], row[1], ruled["event"], {"title": f"{TITLE} @walker"})
    assert conn.execute("SELECT level FROM inbox_item WHERE agent_id = ?", (walker.id,)).fetchone()[0] == 2
    with db.write(conn):
        conn.execute("DELETE FROM item WHERE id = ?", (ruled["event"],))
    assert TITLE not in walker.get(f"{API}/inbox").text


def test_a_task_from_a_private_message_and_a_goal_from_a_private_event_are_private(owner, mail, ruled):
    for path, marked in ((f"{UI}/messages/{mail['filed']}/task", True), (f"{UI}/messages/{mail['copy']}/task", True),
                         (f"{UI}/messages/{mail['plain']}/task", False), (f"{UI}/events/{ruled['event']}/goal", True),
                         (f"{UI}/events/{ruled['plain']}/goal", False)):
        r = owner.post(path)
        assert r.status_code == 201 and r.json()["private"] is marked, (path, r.text)
