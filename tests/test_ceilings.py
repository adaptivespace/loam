"""Per-task ceilings and #private goals (ADR 0066's amendment).

- A task's ceiling: a run started for it reads up to the ceiling, never its agent's whole clearance. Everything above it
  is hidden (a scope, a vault, a #private goal), the run's level never rises above it, and so it writes where a
  run at that level may. Lowering it is free; raising or removing it takes a fresh code; only you set it.
- #private goals: marked by you (or any agent; only you unmark), inherited by every subgoal, hidden from every run below
  `private` at one choke point (loam.goals.visible). The route walk below calls every agent GET route with a #private
  goal present, for a run of an agent cleared `restricted` and for a run whose ceiling is `restricted`. A `private` run
  writes #private goals, never a restricted vault. A time-block and a shared calendar feed say "Busy".
- #private notes: a note tagged `#private` in a vault others read is hidden from the same runs, in the
  notes' one filter (loam.notes.shown); the walks take its vault, path and commit too. No agent takes the tag off.
Every name and note here is made up."""

import re
import sqlite3
from contextlib import closing
from datetime import date

import pytest

from conftest import cleared
from fake_vault import VaultRemote
from test_caldav import cal, remote  # noqa: F401  (fixtures)
from test_feeds import SAT, TZ, add, events, feed, fernet  # noqa: F401  (fixture: fernet)
from test_feeds import conn as feed_conn  # noqa: F401  (fixture)
from test_mcp import API, bearer, goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_integrations import sync
from test_notes import RESULTING, connect
from test_runs import conn  # noqa: F401  (fixture)
from loam import agents, db, feeds, goals, tokens
from loam.agents import OWNER_ID

UI, AGENTS, INT = "/ui/api", "/ui/api/agents", "/ui/api/integrations"
SECRET = "Zebra clinic appointment"  # the #private goal's title: never in an answer below private


def agent(app, owner, name: str, *scopes: str, **more):
    made = owner.post(AGENTS, json=cleared(owner, {"name": name, "scopes": list(scopes), **more}))
    assert made.status_code == 201, made.text
    a = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
    a.id = made.json()["id"]
    return a


def level(conn, run) -> int:
    return conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def private_goal(owner, **body) -> dict:
    g = goal(owner, title=SECRET, start_time="09:00", end_time="10:00", private=True, tags=["wellbeing"], **body)
    assert g["private"] is True
    return g


def task_with_ceiling(owner, assignee, ceiling: str | None, **body) -> dict:
    t = goal(owner, title="Write the daily report", assignee_id=assignee.id, **body)
    r = owner.patch(f"{UI}/goals/{t['id']}", json={"ceiling": ceiling})
    assert r.status_code == 200 and r.json()["ceiling"] == ceiling, r.text
    return t


# --- the route walk -------------------------------------------------------------------------------------------------


LEAKS = (SECRET, "bring the referral", "the second floor", "zebra.txt", '"wellbeing"')  # its title, subgoal, comment, file and tag
ZEBRA = "Clinic/Zebra.md"  # the #private note: its title, path and text never in an answer below private
NOTE_LEAKS = ("Zebra clinic notes", "Clinic/Zebra", "Clinic%2FZebra", "the third floor")


def walk(run, secret: dict, run_id: int, note: dict | None = None) -> list[str]:
    """Every GET route an agent's run reaches (loam.tokens.READS), its ids the #private goal's (or its comment's and
    file's), and with `note` the #private note's vault, path and the commit that added it, with a window and a search
    that would hold them: the paths whose answer names any of it (an id the caller sent, said back in a 404, names
    nothing)."""
    ids = {"goal_id": secret["id"], "attachment_id": secret["attachment"], "comment_id": secret["comment"], "run_id": str(run_id)}
    query = {"from": "2026-10-19", "to": "2026-10-26", "q": "Zebra", "open": "true", "tag": "wellbeing"}
    if note is not None:
        ids |= {"vault_id": str(note["vault_id"]), "path": ZEBRA, "sha": note["sha"]}
        query |= {"path": ZEBRA}
    leaked = []
    for (method, path) in sorted(tokens.READS):
        if method != "GET":
            continue
        url = re.sub(r"\{(\w+)(:path)?\}", lambda m: ids.get(m[1], "1"), path)
        r = run.get(f"{API}{url}", params=query)
        if any(leak in r.text for leak in LEAKS + (NOTE_LEAKS if note else ())) or (r.status_code == 200 and secret["id"] in r.text):
            leaked.append(f"{path}: {r.status_code} {r.text[:200]}")
    if note is not None:  # and the note that links to it, and its vault's list without a path
        for r in (run.get(f"{API}/vaults/{note['vault_id']}/notes/Plans.md"), run.get(f"{API}/vaults/{note['vault_id']}/notes"),
                  run.get(f"{API}/vaults/{note['vault_id']}/changes")):
            if any(leak in r.text for leak in NOTE_LEAKS):
                leaked.append(f"{r.url}: {r.status_code} {r.text[:200]}")
    return leaked


def note_write_walk(run, note: dict) -> list[str]:
    """Every note write an agent's run reaches, at the #private note's path, as it is and spelled otherwise, with its
    etag: each must be `404`, naming nothing, and writing nothing."""
    v, etag = note["vault_id"], note["etag"]
    calls = [("PUT", ZEBRA, {"json": {"body": "x"}}), ("PUT", ZEBRA, {"json": {"body": "x", "etag": etag}}),
             ("PUT", ZEBRA.lower(), {"json": {"body": "x"}}), ("PUT", ZEBRA + " ", {"json": {"body": "x"}}),
             ("PUT", ZEBRA.lower() + "/x.md", {"json": {"body": "x"}}), ("PUT", ZEBRA + "/x.md", {"json": {"body": "x"}}),  # a folder on its way
             ("PATCH", ZEBRA, {"json": {"append": "x"}}), ("PATCH", ZEBRA, {"json": {"edits": [{"old": "third", "new": "x"}], "etag": etag}}),
             ("PATCH", ZEBRA, {"json": {"edits": [{"old": "nothing like it", "new": "x"}], "etag": etag}})]
    leaked = []
    for method, path, kw in calls:
        r = run.request(method, f"{API}/vaults/{v}/notes/{path}", **kw)
        if r.status_code != 404 or any(leak in r.text for leak in NOTE_LEAKS):
            leaked.append(f"{method} {path} {kw}: {r.status_code} {r.text[:200]}")
    return leaked


def write_walk(run, secret: dict, targets: dict) -> list[str]:
    """Every goal, comment, file, event and inbox write an agent's run reaches, each sending one of the #private goal's
    ids (its own, a subgoal's, its comment's or file's, its linked event's, its inbox item's) where a write takes one:
    the path, a new goal's `id` or `new_id` (a retry hands back what has that id), a parent, a comment's `id`, an
    `event_id`. The ones whose answer names any of it, or that went through (but the event's own change, whose answer
    must not name the goal): each must be 404, which says back only the id sent, or refused without naming it."""
    g, sub, plain, occ, ev = secret["id"], secret["sub"], targets["plain"], targets["occurrence"], targets["event"]
    new = {"title": "x", "horizon": "day", "date": "2026-10-20"}
    calls = [
        ("POST", "/goals", {"json": new | {"id": g}}), ("POST", "/goals", {"json": new | {"id": sub}}),
        ("POST", "/goals", {"json": {"title": "x", "parent_id": g}}), ("POST", "/goals", {"json": {"title": "x", "event_id": ev}}),
        ("PATCH", f"/goals/{g}", {"json": {"title": "x"}}), ("PATCH", f"/goals/{sub}", {"json": {"done_date": "2026-10-20"}}),
        ("PATCH", f"/goals/{plain}", {"json": {"parent_id": g}}), ("DELETE", f"/goals/{g}", {}),
        ("POST", f"/goals/{g}/move", {"json": {"horizon": "week", "date": "2026-10-19"}}),
        ("POST", f"/goals/{plain}/move", {"json": {"parent_id": g}}),
        ("POST", f"/goals/{occ}/move", {"json": {"horizon": "week", "date": "2026-10-19", "new_id": g}}),
        ("POST", f"/goals/{g}/plan-again", {"json": {"horizon": "day", "date": "2026-10-21"}}),
        ("POST", f"/goals/{plain}/plan-again", {"json": {"horizon": "day", "date": "2026-10-21", "id": g}}),
        ("POST", f"/goals/{g}/restore", {}), ("POST", f"/goals/{g}/block", {}),
        ("POST", f"/goals/{g}/comments", {"json": {"body_md": "x"}}),
        ("POST", f"/goals/{plain}/comments", {"json": {"body_md": "x", "id": secret["comment"]}}),
        ("PATCH", f"/comments/{secret['comment']}", {"json": {"body_md": "x"}}), ("DELETE", f"/comments/{secret['comment']}", {}),
        ("POST", f"/goals/{g}/attachments", {"files": {"file": ("x.txt", b"x", "text/plain")}}),
        ("POST", f"/goals/{plain}/attachments", {"files": {"file": ("x.txt", b"x", "text/plain")}, "data": {"id": secret["attachment"]}}),
        ("DELETE", f"/attachments/{secret['attachment']}", {}),
        ("PATCH", f"/events/{ev}", {"json": {"title": "Q4 planning, renamed"}}),
        *([("POST", f"/inbox/{targets['item']}/done", {})] if targets.get("item") else []),
    ]
    named = (g, sub, secret["comment"], secret["attachment"])
    leaked = []
    for method, path, kw in calls:
        r = run.request(method, f"{API}{path}", **kw)
        went = r.status_code < 400 and not path.startswith("/events")
        if went or any(leak in r.text for leak in LEAKS) or (r.status_code != 404 and any(i in r.text for i in named)):
            leaked.append(f"{method} {path} {kw}: {r.status_code} {r.text[:200]}")
    return leaked


@pytest.fixture
def targets(owner, cal, secret) -> dict:
    """Beside the #private goal: an event linked to it, an ordinary goal and a repeating one's occurrence to write to."""
    ev = owner.post(f"{UI}/events", json={"source_id": cal["source"]["id"], "title": "Q4 planning", "start": "2026-10-21T15:00:00+02:00",
                                          "end": "2026-10-21T16:00:00+02:00"}).json()
    assert owner.post(f"{UI}/events/{ev['id']}/links", json={"goal_id": secret["id"]}).status_code == 201
    return {"event": ev["id"], "plain": goal(owner, title="Book the venue")["id"],
            "occurrence": goal(owner, title="Stand-up", recur={"freq": "daily"})["id"]}


def item_on(conn, agent_id: int, goal_id: str) -> int:
    return conn.execute("SELECT id FROM inbox_item WHERE agent_id = ? AND goal_id = ?", (agent_id, goal_id)).fetchone()[0]


@pytest.fixture
def secret(owner) -> dict:
    """A #private goal with a subgoal, a comment, a file and a tag of its own, beside an ordinary goal."""
    g = private_goal(owner)
    sub = owner.post(f"{UI}/goals", json={"title": "Zebra: bring the referral", "parent_id": g["id"]}).json()
    assert sub["private"] is True  # inherited
    comment = owner.post(f"{UI}/goals/{g['id']}/comments", json={"body_md": "Zebra: the second floor"}).json()
    file = owner.post(f"{UI}/goals/{g['id']}/attachments", files={"file": ("zebra.txt", b"Zebra", "text/plain")}).json()
    goal(owner, title="Plan the offsite", start_time="11:00")
    return g | {"comment": comment["id"], "attachment": file["id"], "sub": sub["id"]}


def test_no_agent_route_names_a_private_goal_to_a_restricted_run(app, owner, orchestrator, conn, secret, targets):
    walker = agent(app, owner, "walker", "read", "write", "calendar", "reading")  # restricted
    assert owner.post(f"{UI}/goals/{secret['id']}/comments", json={"body_md": "@walker the second floor"}).status_code == 201
    assert conn.execute("SELECT count(*) FROM inbox_item WHERE agent_id = ? AND goal_id = ?", (walker.id, secret["id"])).fetchone()[0] == 1
    run = run_as(app, owner, orchestrator, walker)  # due by that mention, which its inbox never shows, nor counts
    assert walk(run, secret, run.run_id) == [] and "1 new inbox item" not in run.get(f"{API}/runs/{run.run_id}/bundle").text
    listed = run.get(f"{API}/goals", params={"from": "2026-10-19", "to": "2026-10-26"}).json()
    titles = [g["title"] for g in listed["goals"]]
    assert "Plan the offsite" in titles and SECRET not in titles and listed["total"] == len(titles)  # the total counts what it sees
    for r in (run.patch(f"{API}/goals/{secret['id']}", json={"title": "x"}), run.delete(f"{API}/goals/{secret['id']}"),
              run.post(f"{API}/goals/{secret['id']}/comments", json={"body_md": "x"}), run.post(f"{API}/goals", json={"title": "x", "parent_id": secret["id"]}),
              run.post(f"{API}/goals/{secret['sub']}/move", json={"parent_id": None})):
        assert error(r) == (404, "not_found"), r.text  # a write can't probe it either
    assert write_walk(run, secret, targets | {"item": item_on(conn, walker.id, secret["id"])}) == []
    assert level(conn, run) == 1


def test_no_agent_route_names_a_private_goal_to_a_run_whose_ceiling_is_restricted(app, owner, orchestrator, conn, secret, targets):
    """The agent is cleared `private`; its task's ceiling is `restricted`: the run sees what a restricted one does, and
    then its agent's next run without the ceiling sees the goal, at `private`."""
    keeper = agent(app, owner, "keeper", "read", "write", "calendar", "reading", "contacts")  # private
    task_with_ceiling(owner, keeper, "restricted")
    assert owner.post(f"{UI}/goals/{secret['id']}/comments", json={"body_md": "@keeper the second floor"}).status_code == 201
    run = run_as(app, owner, orchestrator, keeper)
    bundle = run.get(f"{API}/runs/{run.run_id}/bundle")
    assert "Write the daily report" in bundle.text and SECRET not in bundle.text
    assert walk(run, secret, run.run_id) == []
    assert write_walk(run, secret, targets | {"item": item_on(conn, keeper.id, secret["id"])}) == []
    refused = run.get(f"{API}/contacts")  # above the ceiling: reads nothing, in the ceiling's words
    assert error(refused) == (403, "clearance") and "This run's ceiling is restricted, and your owner's contacts are private" in refused.text
    assert level(conn, run) == 1
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{AGENTS}/{keeper.id}/run-now")
    run = run_as(app, owner, orchestrator, keeper)  # no task with a ceiling: up to its clearance
    assert SECRET in run.get(f"{API}/goals/{secret['id']}").text and level(conn, run) == 2
    assert len(walk(run, secret, run.run_id)) > 5  # the walk finds it where it may be read


def test_a_body_refused_before_its_goal_is_looked_up_says_nothing_of_a_private_goal_it_cant_see(app, owner, orchestrator, conn, secret):
    """A blank or null title and a file not sent as a form are refused before the route looks its goal up: `422` for the
    #private goal's id as for any other, for a run cleared `restricted`, a run under a `restricted` ceiling and a run of an
    agent with `assigned`, cleared `private`, whose reach doesn't hold it; none of them raised for it (goals.REFUSALS
    raises only for a goal `check_write` let through)."""
    walker = agent(app, owner, "walker", "read", "write")  # restricted
    keeper = agent(app, owner, "keeper", "read", "write", "contacts")  # private, under the task's ceiling
    task_with_ceiling(owner, keeper, "restricted")
    worker = agent(app, owner, "worker", "assigned", "write", clearance="private")  # the goal is not in its reach
    goal(owner, title="File the receipts", assignee_id=worker.id)  # its own task, so it has a run
    for who, at in ((walker, 1), (keeper, 1), (worker, 0)):  # all goals, or its share: nothing more
        run = run_as(app, owner, orchestrator, who)
        assert run.get(f"{API}/goals/{secret['id']}").status_code == 404
        for r in (run.patch(f"{API}/goals/{secret['id']}", json={"title": " "}), run.patch(f"{API}/goals/{secret['id']}", json={"title": None}),
                  run.post(f"{API}/goals/{secret['id']}/attachments", json={"name": "x.txt"})):
            assert error(r) == (422, "invalid") and SECRET not in r.text, r.text
        assert level(conn, run) == at, who.id


def test_a_run_under_a_restricted_ceiling_is_never_told_which_goal_led_it(app, owner, orchestrator, conn):
    """A private item on a goal leads into the reach of an agent cleared private (goals.led_by); one on a #private goal
    leads nothing in, as the goal's own mark covers it. Under a restricted ceiling the run is raised only to restricted,
    and its reason, which a 403 level repeats, names neither the goal nor the item: the item is withheld from it."""
    keeper, other = agent(app, owner, "keeper", "read", "write", clearance="private"), agent(app, owner, "other", "write")
    marked, g = private_goal(owner), goal(owner, title="Plan the review")

    def item(goal_id: str) -> None:
        with db.write(conn):
            conn.execute("INSERT INTO inbox_item (agent_id, kind, goal_id, author_id, chain_depth, created_at, level) VALUES (?, 'assigned', ?, ?, 1, ?, 2)",
                         (keeper.id, goal_id, other.id, "2026-10-20T09:00:00.000Z"))
    item(marked["id"])
    assert goals.led_by(conn, keeper.id, None) == (0, "")
    item(g["id"])
    task_with_ceiling(owner, keeper, "restricted")
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/runs/{run.run_id}/bundle").status_code == 200 and level(conn, run) == 1
    assert run.get(f"{API}/tags").status_code == 200  # a goal read too
    why = conn.execute("SELECT level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]
    assert "Plan the review" not in why and SECRET not in why and "#private" not in why, why
    acting = agents.ACTING_RUN.set(run.run_id)  # the run's own request, as the gate binds it
    try:
        refused = agents.level_refused(conn, keeper.id, "a standard calendar", "standard")
    finally:
        agents.ACTING_RUN.reset(acting)
    assert refused is not None and refused.code == "level" and "Plan the review" not in refused.message
    assert goals.led_by(conn, keeper.id, None) == (2, "an assigned task on “Plan the review”, marked private when other wrote it")  # without the ceiling


# --- #private notes --------------------------------------------------------------------------------------------------


@pytest.fixture
def marked(app, owner, monkeypatch) -> dict:
    """Work, a vault colleagues read (restricted), with a #private note (the tag in its text, an append-only note by the
    vault's settings) linking to Ana's note, and a note linking to it."""
    remote = VaultRemote(monkeypatch)
    vault_id = connect(owner, remote, name="Work", tags=("work",), level="restricted", append_only_paths=[ZEBRA])
    remote.write("People/Ana.md", "---\ntitle: Ana\n---\nAna runs the offsite.\n")
    remote.write(ZEBRA, "---\ntitle: Zebra clinic notes\ntags: [wellbeing]\n---\nZebra: the third floor, with [[Ana]]. #private\n")
    remote.write("Plans.md", "---\ntitle: Plans\n---\nSee [[Zebra]] first.\n")
    sync(app, vault_id)
    mine = owner.get(f"{UI}/vaults/{vault_id}/notes/{ZEBRA}").json()
    assert mine["private"] is True
    return {"vault_id": vault_id, "sha": remote.log("-2", "--format=%H").split()[1], "etag": mine["etag"], "remote": remote}


def test_no_agent_route_names_a_private_note_to_a_restricted_run(app, owner, orchestrator, conn, secret, marked):
    v = marked["vault_id"]
    walker = agent(app, owner, "walker", "read", "write", vault_grants=[{"vault_id": v, "level": "write"}])  # restricted
    run = run_as(app, owner, orchestrator, walker)
    assert walk(run, secret, run.run_id, marked) == []
    for r in (run.get(f"{API}/vaults/{v}/notes/{ZEBRA}"), run.get(f"{API}/vaults/{v}/changes/{marked['sha']}/diff", params={"path": ZEBRA})):
        assert error(r) == (404, "not_found"), r.text  # as a note that isn't there
    assert run.get(f"{API}/vaults/{v}/notes/Plans.md").json()["links"] == [{"target": "Zebra", "path": None, "withheld": True}]  # not broken
    listed = run.get(f"{API}/vaults/{v}/notes").json()
    shown = next(x for x in run.get(f"{API}/vaults").json()["vaults"] if x["id"] == v)
    items = conn.execute("SELECT count(*) FROM item i JOIN integration_source s ON s.id = i.source_id WHERE s.integration_id = ?", (v,)).fetchone()[0]
    assert listed["total"] == len(listed["notes"]) == shown["note_count"] == items - 1  # counts what it sees
    assert note_write_walk(run, marked) == []
    assert level(conn, run) == 1 and marked["remote"].read(ZEBRA).endswith("#private\n")  # nothing written


def test_no_agent_route_names_a_private_note_to_a_run_whose_ceiling_is_restricted(app, owner, orchestrator, conn, secret, marked):
    """Cleared `private`, under a `restricted` ceiling: as a restricted run. Its next run without one reads the note, at
    `private`, and so writes no longer to Work, which colleagues read."""
    v = marked["vault_id"]
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", vault_grants=[{"vault_id": v, "level": "write"}])  # private
    task_with_ceiling(owner, keeper, "restricted")
    run = run_as(app, owner, orchestrator, keeper)
    assert walk(run, secret, run.run_id, marked) == [] and note_write_walk(run, marked) == []
    assert run.put(f"{API}/vaults/{v}/notes/Reports/Daily.md", json={"body": "The offsite is planned."}).status_code == 201
    assert level(conn, run) == 1
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{AGENTS}/{keeper.id}/run-now")
    run = run_as(app, owner, orchestrator, keeper)  # up to its clearance
    assert run.get(f"{API}/vaults/{v}/notes/{RESULTING}").status_code == 200 and level(conn, run) == 1
    got = run.get(f"{API}/vaults/{v}/notes/{ZEBRA}")
    assert got.status_code == 200 and got.json()["private"] is True and level(conn, run) == 2
    assert conn.execute("SELECT level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == "a #private note in Work"
    assert error(run.put(f"{API}/vaults/{v}/notes/Reports/Daily.md", json={"body": "x"})) == (403, "level")
    assert len(walk(run, secret, run.run_id, marked)) > 5  # the walk finds it where it may be read


def test_reading_a_private_note_by_its_path_a_search_or_a_diff_reads_it_at_private(app, owner, orchestrator, conn, marked):
    """For a run that may read it (cleared `private`): the note by its path, a search hit or a diff of it hand it, and
    raise the run to `private`; one that doesn't name it, to its vault's level."""
    v = marked["vault_id"]
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", vault_grants=[{"vault_id": v, "level": "read"}])  # private
    for read in (lambda run: run.get(f"{API}/vaults/{v}/notes/{ZEBRA}"), lambda run: run.get(f"{API}/search", params={"q": "Zebra clinic"}),
                 lambda run: run.get(f"{API}/vaults/{v}/changes/{marked['sha']}/diff", params={"path": ZEBRA})):
        run = run_as(app, owner, orchestrator, keeper)
        assert run.get(f"{API}/vaults/{v}/notes", params={"path": "📘 Knowledge"}).status_code == 200 and level(conn, run) == 1
        got = read(run)
        assert got.status_code == 200 and ("Zebra" in got.text or ZEBRA in got.text), got.text
        assert level(conn, run) == 2
        run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
        owner.post(f"{AGENTS}/{keeper.id}/run-now")


def test_a_private_cleared_curator_in_a_restricted_vault_isnt_raised_by_lists_links_or_backlinks(app, owner, orchestrator, conn, marked):
    """A run that may read #private notes but isn't at `private` yet isn't handed one it didn't ask for: lists,
    the changes and the vault's settings leave it out, a link to it says `withheld`, and Ana's note, which it links to,
    lists no backlink from it. So the run stays at Work's level and still writes there. A write whose case-twin is the
    note (`409`/`422` would name it) raises it, and is refused (F7)."""
    v = marked["vault_id"]
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", vault_grants=[{"vault_id": v, "level": "write"}])  # private
    run = run_as(app, owner, orchestrator, keeper)
    for r in (run.get(f"{API}/vaults/{v}/notes"), run.get(f"{API}/vaults/{v}/notes", params={"path": "Clinic"}),
              run.get(f"{API}/vaults/{v}/notes", params={"q": "third floor"}), run.get(f"{API}/vaults/{v}/changes"), run.get(f"{API}/vaults")):
        assert r.status_code == 200 and not any(leak in r.text for leak in NOTE_LEAKS), r.text
    assert run.get(f"{API}/vaults/{v}/notes/Plans.md").json()["links"] == [{"target": "Zebra", "path": None, "withheld": True}]
    ana = run.get(f"{API}/vaults/{v}/notes/People/Ana.md").json()
    assert ana["backlinks"] == [] and ana["backlinks_total"] == 0
    assert level(conn, run) == 1
    wrote = run.put(f"{API}/vaults/{v}/notes/Reports/Daily.md", json={"body": "Ana runs the offsite."})
    assert wrote.status_code == 201, wrote.text
    twin = run.put(f"{API}/vaults/{v}/notes/{ZEBRA.lower()}", json={"body": "x"})
    assert error(twin) == (403, "level") and not any(leak in twin.text for leak in NOTE_LEAKS), twin.text
    assert level(conn, run) == 2


def test_a_write_under_a_note_is_refused_saying_why_never_a_500(app, owner, marked):
    """A note can't be a folder too: your write (or anyone's) at `Plans.md/x.md` is `422`, not the disk's error."""
    v = marked["vault_id"]
    r = owner.put(f"{UI}/vaults/{v}/notes/Plans.md/x.md", json={"body": "x"})
    assert error(r) == (422, "refused") and "Plans.md is a note there already" in r.text, r.text
    marked["remote"].write("Old.md/Inner.md", "Inside.\n")
    sync(app, v)
    r = owner.put(f"{UI}/vaults/{v}/notes/Old.md", json={"body": "x"})  # nor where a folder is
    assert error(r) == (422, "refused") and "Old.md is a folder there already" in r.text, r.text
    r = owner.put(f"{UI}/vaults/{v}/notes/Clinic/Zebra.md/x.md", json={"body": "x"})
    assert error(r) == (422, "refused"), r.text


def test_no_agent_takes_private_off_a_note_and_you_can(app, owner, orchestrator, conn, monkeypatch):
    """In Home, a vault only you read (private), so a run that read the note may write it back."""
    remote = VaultRemote(monkeypatch)
    home = connect(owner, remote, name="Home", tags=("home",), level="private")
    remote.write(ZEBRA, "---\ntitle: Zebra clinic notes\ntags: [health, private]\n---\nZebra: the third floor. #private\n")
    sync(app, home)
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", vault_grants=[{"vault_id": home, "level": "write"}])  # private
    run = run_as(app, owner, orchestrator, keeper)
    path = f"{API}/vaults/{home}/notes/{ZEBRA}"
    etag = run.get(path).json()["etag"]
    for r in (run.patch(path, json={"edits": [{"old": " #private", "new": ""}, {"old": ", private]", "new": "]"}], "etag": etag}),
              run.put(path, json={"body": "---\ntitle: Zebra clinic notes\n---\nZebra: the third floor.\n", "etag": etag})):
        assert error(r) == (403, "level") and "Only your owner takes #private off a note" in r.text, r.text
    assert remote.read(ZEBRA).endswith("#private\n")  # nothing written
    kept = run.patch(path, json={"edits": [{"old": " #private", "new": " Bring the card."}], "etag": etag})  # its tags still say it
    assert kept.status_code == 200, kept.text
    assert run.patch(path, json={"append": "#privacy notes"}).status_code == 200  # an append never takes it off
    mine = owner.get(f"{UI}/vaults/{home}/notes/{ZEBRA}").json()
    assert mine["private"] is True
    unmarked = owner.put(f"{UI}/vaults/{home}/notes/{ZEBRA}", json={"body": "---\ntitle: Zebra clinic notes\n---\nAll done.\n", "etag": mine["etag"]})
    assert unmarked.status_code == 200 and unmarked.json()["private"] is False, unmarked.text


# --- ceilings --------------------------------------------------------------------------------------------------------


@pytest.fixture
def work(owner, monkeypatch) -> int:
    """A vault colleagues read: restricted."""
    return connect(owner, VaultRemote(monkeypatch), name="Work", level="restricted")


def test_a_task_at_a_restricted_ceiling_hides_private_data_and_writes_to_a_restricted_vault(app, owner, orchestrator, conn, work, secret):
    """The owner's case: a daily report at `restricted`, for an agent cleared `private`, never sees a #private item, so
    the report goes to a vault colleagues read. Without the ceiling, the same agent's run that reads contacts can't."""
    assert owner.post(f"{UI}/contacts", json={"name": "Bea Quillfeather"}).status_code == 201
    reporter = agent(app, owner, "reporter", "read", "write", "contacts", vault_grants=[{"vault_id": work, "level": "write"}])
    task_with_ceiling(owner, reporter, "restricted")
    run = run_as(app, owner, orchestrator, reporter)
    found = run.get(f"{API}/search", params={"q": "Zebra"}).json()
    assert SECRET not in str(found) and "Bea Quillfeather" not in str(run.get(f"{API}/search", params={"q": "Quillfeather"}).json()["groups"])
    assert run.get(f"{API}/vaults/{work}/notes/{RESULTING}").status_code == 200
    wrote = run.put(f"{API}/vaults/{work}/notes/Reports/Daily.md", json={"body": "The offsite is planned."})
    assert wrote.status_code == 201, wrote.text
    assert level(conn, run) == 1
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{AGENTS}/{reporter.id}/run-now")
    run = run_as(app, owner, orchestrator, reporter)  # no ceiling: it reads contacts, and is private
    assert run.get(f"{API}/contacts").status_code == 200 and level(conn, run) == 2
    assert error(run.put(f"{API}/vaults/{work}/notes/Reports/Daily.md", json={"body": "x"})) == (403, "level")


def test_a_runs_level_never_rises_above_its_ceiling(app, owner, orchestrator, conn):
    """A read that forgot to hide (here: raising it directly) is refused, not let through above the ceiling."""
    from loam import agents
    from loam.http import ApiError
    reporter = agent(app, owner, "reporter", "read", "write", "contacts")
    task_with_ceiling(owner, reporter, "standard")
    run = run_as(app, owner, orchestrator, reporter)
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 0
    with pytest.raises(ApiError) as refused:
        agents.taint(conn, run.run_id, 1, "a note at that level")
    assert refused.value.code == "clearance" and level(conn, run) == 0
    assert error(run.get(f"{API}/goals", params={"open": "true"})) == (403, "clearance")  # all goals: restricted, above it


def test_a_task_with_a_lower_ceiling_waits_for_its_own_run(app, owner, orchestrator, conn):
    """A run reads up to the lowest ceiling of the tasks it starts with; an open task whose ceiling is below what a run
    reads isn't handed to that run."""
    reporter = agent(app, owner, "reporter", "read", "write", "contacts")
    t = task_with_ceiling(owner, reporter, "restricted")
    run = run_as(app, owner, orchestrator, reporter)
    assert run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"][0]["goal_id"] == t["id"]
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    owner.post(f"{AGENTS}/{reporter.id}/run-now")
    run = run_as(app, owner, orchestrator, reporter)  # Run now: no ceiling, so the task waits
    assert [x["goal_id"] for x in run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"]] == []
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] is None
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    # passed over, left open: the agent is due for a run of its own, at its ceiling, which hands it
    assert reporter.id in [d["agent_id"] for d in orchestrator.get(f"{API}/runs/due").json()["due"]]
    run = run_as(app, owner, orchestrator, reporter)
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 1
    assert [x["goal_id"] for x in run.get(f"{API}/runs/{run.run_id}/bundle").json()["tasks"]] == [t["id"]]
    run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"})
    assert reporter.id not in [d["agent_id"] for d in orchestrator.get(f"{API}/runs/due").json()["due"]]  # handed: no loop


def test_lowering_a_ceiling_is_free_raising_or_removing_it_takes_the_code_and_only_you_set_it(app, owner, conn):
    reporter = agent(app, owner, "reporter", "read", "write", "contacts")
    t = goal(owner, title="Write the daily report", assignee_id=reporter.id, recur={"freq": "daily"})
    path = f"{UI}/goals/{t['id']}"
    assert owner.patch(path, json={"ceiling": "restricted"}).json()["ceiling"] == "restricted"  # set: free
    assert owner.patch(path, json={"ceiling": "standard"}).json()["ceiling"] == "standard"  # lowered: free
    for raised in ({"ceiling": "restricted"}, {"ceiling": None}):
        assert error(owner.patch(path, json=raised)) == (400, "code_required"), raised
        r = owner.patch(path, json=raised | {"code": owner.code()})
        assert r.status_code == 200 and r.json()["ceiling"] == raised["ceiling"], r.text
        if raised["ceiling"] == "restricted":
            assert owner.patch(path, json={"ceiling": "standard"}).status_code == 200
    rows = conn.execute("SELECT fields FROM destination_log WHERE fields LIKE 'goals.%.ceiling'").fetchall()
    assert len(rows) == 2  # each raise audited
    assert error(reporter.patch(f"{API}/goals/{t['id']}", json={"ceiling": "private"})) == (403, "owner_only")


# --- #private goals --------------------------------------------------------------------------------------------------


def test_the_marker_is_inherited_kept_by_a_move_and_only_you_remove_it(app, owner, orchestrator):
    keeper = agent(app, owner, "keeper", "read", "write", "contacts")  # private: it sees them
    parent = goal(owner, title="Move house")
    child = owner.post(f"{UI}/goals", json={"title": "Pack the books", "parent_id": parent["id"]}).json()
    assert owner.patch(f"{UI}/goals/{parent['id']}", json={"private": True}).json()["private"] is True
    assert owner.get(f"{UI}/goals/{child['id']}").json()["private"] is True  # its subtree with it
    later = keeper.post(f"{API}/goals", json={"title": "Book the van", "parent_id": parent["id"]}).json()
    assert later["private"] is True  # made under it
    moved = owner.patch(f"{UI}/goals/{child['id']}", json={"parent_id": None, "horizon": "day", "date": "2026-10-20"})
    assert moved.status_code == 200 and moved.json()["private"] is True  # moving never unmarks
    for who, path in ((keeper, f"{API}/goals/{child['id']}"), (keeper, f"{API}/goals/{parent['id']}")):
        refused = who.patch(path, json={"private": False})
        assert error(refused) == (403, "level") and "only your owner" in refused.json()["error"]["message"]
    assert error(owner.patch(f"{UI}/goals/{later['id']}", json={"private": False})) == (422, "invalid")  # its parent is #private
    assert owner.patch(f"{UI}/goals/{parent['id']}", json={"private": False}).json()["private"] is False
    assert owner.get(f"{UI}/goals/{later['id']}").json()["private"] is True  # each subgoal stays, until it's unmarked itself
    assert owner.patch(f"{UI}/goals/{later['id']}", json={"private": False}).json()["private"] is False
    plain = goal(owner, title="Water the plants")
    assert keeper.patch(f"{API}/goals/{plain['id']}", json={"private": True}).json()["private"] is True  # marking only narrows


def test_moving_a_task_under_a_private_goal_needs_its_assignees_cleared_for_private(app, owner):
    """A goal moved under a #private one becomes #private with its subtree: refused (422, naming the agent) while any
    task in it is assigned to an agent below `private`, which would lose it, by PATCH and by move alike."""
    helper = agent(app, owner, "helper", "assigned", "write", clearance="restricted")
    secret = private_goal(owner)
    task = goal(owner, title="Book the dentist")
    owner.post(f"{UI}/goals", json={"title": "Call them", "parent_id": task["id"], "assignee_id": helper.id})
    for r in (owner.patch(f"{UI}/goals/{task['id']}", json={"parent_id": secret["id"]}),
              owner.post(f"{UI}/goals/{task['id']}/move", json={"parent_id": secret["id"]})):
        assert error(r) == (422, "invalid") and "helper's clearance is restricted" in r.json()["error"]["message"], r.text
    assert owner.get(f"{UI}/goals/{task['id']}").json()["private"] is False  # nothing written


def test_a_restored_goal_makes_the_subgoals_it_takes_back_private(app, owner, conn):
    """Restore re-adopts what its delete orphaned: under a #private goal they're #private, as any subgoal is,
    except one with a task assigned below `private`, which stays top-level."""
    helper = agent(app, owner, "helper", "assigned", "write", clearance="restricted")
    parent = goal(owner, title="Move house")
    kid = owner.post(f"{UI}/goals", json={"title": "Pack the books", "parent_id": parent["id"]}).json()
    theirs = owner.post(f"{UI}/goals", json={"title": "Order boxes", "parent_id": parent["id"], "assignee_id": helper.id}).json()
    assert owner.delete(f"{UI}/goals/{parent['id']}").status_code == 204
    conn.execute("UPDATE goal SET private = 1 WHERE id = ?", (parent["id"],))  # marked while deleted: as a marked ancestor's subtree would
    conn.commit()
    assert owner.post(f"{UI}/goals/{parent['id']}/restore").status_code == 200
    back = owner.get(f"{UI}/goals/{kid['id']}").json()
    assert (back["parent_id"], back["private"]) == (parent["id"], True)
    kept = owner.get(f"{UI}/goals/{theirs['id']}").json()
    assert (kept["parent_id"], kept["private"]) == (None, False)


def test_a_hidden_goals_children_inbox_item_and_tags_are_as_if_unknown(app, owner, orchestrator, conn, secret):
    """GET /goals?parent_id= of a #private goal is 404, as an unknown parent's; its inbox item can't be marked done
    (404); a tag only #private goals and deleted ones carry isn't listed."""
    walker = agent(app, owner, "walker", "read", "write")  # restricted
    assert owner.post(f"{UI}/goals/{secret['id']}/comments", json={"body_md": "@walker the second floor"}).status_code == 201
    gone = goal(owner, title="Old plan", tags=["wellbeing"])
    assert owner.delete(f"{UI}/goals/{gone['id']}").status_code == 204
    run = run_as(app, owner, orchestrator, walker)
    assert error(run.get(f"{API}/goals", params={"parent_id": secret["id"]})) == (404, "not_found")
    assert error(run.get(f"{API}/goals", params={"parent_id": "01M8T000000000000000000000"})) == (404, "not_found")
    assert error(run.post(f"{API}/inbox/{item_on(conn, walker.id, secret['id'])}/done")) == (404, "not_found")
    assert "wellbeing" not in run.get(f"{API}/tags").text
    assert "wellbeing" in owner.get(f"{UI}/tags").text


def test_a_private_run_writes_private_goals_but_no_restricted_vault(app, owner, orchestrator, conn, work):
    """Only you read loam's database, so a `private` run creates and edits #private goals; it still may
    not write into any other restricted destination, and a goal it makes is #private whatever it asked."""
    assert owner.post(f"{UI}/contacts", json={"name": "Ana Novak"}).status_code == 201
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", vault_grants=[{"vault_id": work, "level": "write"}])
    plain = goal(owner, title="Call the venue")
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/contacts").status_code == 200 and level(conn, run) == 2
    made = run.post(f"{API}/goals", json={"title": "Call Ana Novak", "horizon": "day", "date": "2026-10-20"})
    assert made.status_code == 201 and made.json()["private"] is True, made.text
    edited = run.patch(f"{API}/goals/{made.json()['id']}", json={"notes_md": "Her number is in contacts"})
    assert edited.status_code == 200, edited.text
    assert error(run.patch(f"{API}/goals/{plain['id']}", json={"title": "Call Ana Novak"})) == (403, "level")  # restricted
    refused = run.put(f"{API}/vaults/{work}/notes/Calls.md", json={"body": "Call Ana Novak"})
    assert error(refused) == (403, "level")


def test_a_private_goal_is_assigned_only_to_an_agent_cleared_for_private(app, owner):
    helper = agent(app, owner, "helper", "assigned", "write", clearance="restricted")
    secret = private_goal(owner)
    refused = owner.patch(f"{UI}/goals/{secret['id']}", json={"assignee_id": helper.id})
    assert error(refused) == (422, "invalid") and "helper's clearance is restricted" in refused.json()["error"]["message"]
    assert error(owner.post(f"{UI}/goals", json={"title": "x", "horizon": "day", "date": "2026-10-20", "private": True,
                                                  "assignee_id": helper.id})) == (422, "invalid")
    mine = goal(owner, title="Book the dentist", assignee_id=helper.id)
    assert error(owner.patch(f"{UI}/goals/{mine['id']}", json={"private": True})) == (422, "invalid")  # nor marked onto it


def test_a_private_goals_time_block_says_busy(owner, remote, cal):
    s = cal["source"]
    assert owner.patch(f"{INT}/{cal['id']}/sources/{s['id']}", json={"time_block": True}).status_code == 200
    secret = owner.post(f"{UI}/goals", json={"title": SECRET, "horizon": "day", "date": "2026-10-21", "start_time": "09:00",
                                             "end_time": "10:00", "private": True}).json()
    blocked = owner.post(f"{UI}/goals/{secret['id']}/block")
    assert blocked.status_code == 201 and blocked.json()["title"] == "Busy", blocked.text
    assert owner.patch(f"{UI}/goals/{secret['id']}", json={"title": "Zebra clinic, second visit"}).status_code == 200
    from test_caldav import on_server
    assert "Zebra" not in on_server(remote, "Busy")  # a title change isn't mirrored either


def test_a_private_goal_is_busy_in_every_shared_feed(feed_conn, fernet):  # noqa: F811
    add(feed_conn, "Zebra clinic #work", start_time="09:00", end_time="10:00", notes_md="Second floor", private=True)
    add(feed_conn, "Zebra paperwork #work", private=True)  # untimed: an all-day "Busy" says nothing
    add(feed_conn, "Prepare slides #work", start_time="11:00")
    row = feed(feed_conn, fernet, detail="full")
    body = feeds.build(feed_conn, row, SAT, TZ).decode()
    assert sorted(events(feed_conn, row)) == ["Busy", "Prepare slides"] and "Zebra" not in body and "Second floor" not in body


# --- the migration ---------------------------------------------------------------------------------------------------


def test_the_migration_adds_the_marker_and_the_ceilings_unmarked_and_none(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        made, _ = goals.create(c, {"title": "x", "horizon": "day", "date": date(2026, 10, 20)}, OWNER_ID)
        row = c.execute("SELECT private, ceiling FROM goal WHERE id = ?", (made["id"],)).fetchone()
        assert tuple(row) == (0, None)
        assert {r[1] for r in c.execute("PRAGMA table_info(agent_run)")} >= {"ceiling", "level"}
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE goal SET ceiling = 3 WHERE id = ?", (made["id"],))
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE goal SET private = NULL WHERE id = ?", (made["id"],))
