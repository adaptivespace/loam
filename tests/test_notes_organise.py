"""Organise my notes (#94, loam.notes_organise): the curator proposes a place in the wiki for each of the notes you had
before it was intelligent, you decide, and loam moves them in one commit, adding only the properties the index needs
that they lack; Put them back reverses it, keeping what you changed since. No note becomes new material by either, and
each keeps its own dates. Every note and name is made up."""

import json
from contextlib import closing

import pytest

from fake_vault import git
from test_integrations import drive, sync
from test_make_intelligent import press, ready, write  # noqa: F401 (ready: a fixture)
from test_mcp import bearer
from test_setup_agents import FAKE, NAME, conn, notes as start, orchestrator, settings  # noqa: F401 (fixtures)
from test_vault_local import folder_of, put
from loam import db, ingest, notes, notes_organise
from loam.integrations import vault

UI = "/ui/api"
API = "/api/v1"
MINE = "Daily/2026-12-01.md"  # `ready`'s note, there before


def curator_of(app, owner, conn):
    """The curator the press made, with a token of its own."""
    row = conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    agent = bearer(app, owner.post(f"{UI}/agents/{row['id']}/tokens").json()["token"])
    agent.id = row["id"]
    return agent


def state(owner, base: int) -> dict:
    r = owner.get(f"{UI}/vaults/{base}/organise")
    assert r.status_code == 200, r.text
    return r.json()


def propose(agent, base: int, folders: dict[str, str]) -> dict:
    """The curator's whole answer: each note it's given in the folder `folders` names (Notes for the rest)."""
    given = agent.get(f"{API}/vaults/{base}/organise/inputs")
    assert given.status_code == 200, given.text
    places = [{"path": n["path"], "sha": n["sha"], "folder": folders.get(n["path"], "Notes"), "summary": f"About {n['title']}."}
              for n in given.json()["notes"]]
    r = agent.post(f"{API}/vaults/{base}/organise/places", json={"places": places})
    assert r.status_code == 200, r.text
    return r.json()


def body_of(text: str) -> str:
    """A note's text after its properties."""
    return notes._parts(text)[2] and "".join(notes._parts(text)[2])


def read(owner, base: int, path: str) -> dict:
    r = owner.get(f"{UI}/vaults/{base}/notes/{path}")
    assert r.status_code == 200, (path, r.text)
    return r.json()


def updated(owner, base: int) -> dict[str, str]:
    """Each note's last change, to the second, as git keeps it (a write's own answer has its milliseconds)."""
    return {n["path"]: n["updated"][:19] for n in owner.get(f"{UI}/vaults/{base}/notes").json()["notes"]}


def pending(conn) -> list[str]:
    job, curator = ingest._reader_job(conn, there=False), conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    return sorted(e["path"] for _, _, e in ingest.pending(conn, curator, job)[0])


def organise(owner, base: int, leave=()) -> dict:
    head = state(owner, base)["head"]
    r = owner.post(f"{UI}/vaults/{base}/organise", json={"head": head, "leave": list(leave)})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def mixed(owner, ready) -> int:
    """`ready`'s base with notes of every kind, some linked, one with properties of its own, one #private, then made
    intelligent."""
    write(owner, ready, "Ideas/Compost.md", "Scraps become soil.\n")
    write(owner, ready, "Ideas/Shed.md", "---\ntitle: My shed\ntype: idea\n---\nSee [[Ideas/Compost]] and [[Compost]] and [[Compost|the heap]].\n")
    write(owner, ready, "Work/Plan.md", "The work plan.\n")
    write(owner, ready, "Home/Plan.md", "The home plan.\n")
    write(owner, ready, "Diary/Secret.md", "Mine alone. #private\n")
    write(owner, ready, "Ideas/Empty.md", "")
    write(owner, ready, "Ideas/By an agent.md", "---\nwritten_by: agent\n---\nAn agent's note.\n")
    write(owner, ready, "Crlf.md", "First line.\r\nSecond line.\r\n")
    done = press(owner, ready)
    assert done.status_code == 200 and done.json()["complete"], done.text
    return ready


def test_the_press_asks_the_curator_and_nothing_moves(owner, app, conn, mixed, settings):
    """Criterion 1's first half: the curator gets a task and is offered only your notes; nothing has moved yet."""
    folder = folder_of(settings, mixed)
    was = git(folder, "rev-parse", "HEAD")
    task = conn.execute("SELECT * FROM goal WHERE title = ?", (notes_organise.TASK_TITLE,)).fetchone()
    assert task is not None and f"Vault: {mixed}" in task["notes_md"]
    assert conn.execute("SELECT 1 FROM inbox_item WHERE goal_id = ? AND kind = 'assigned'", (task["id"],)).fetchone()  # it reaches it at once
    got = state(owner, mixed)
    assert (got["state"], got["placed"], got["offered"]) == ("asking", 0, 6)
    agent = curator_of(app, owner, conn)
    given = agent.get(f"{API}/vaults/{mixed}/organise/inputs").json()
    assert sorted(n["path"] for n in given["notes"]) == ["Crlf.md", MINE, "Home/Plan.md", "Ideas/Compost.md", "Ideas/Shed.md", "Work/Plan.md"]
    assert given["pending"] == 6 and given["folders"] == list(notes_organise.FOLDERS)
    shed = next(n for n in given["notes"] if n["path"] == "Ideas/Shed.md")
    assert (shed["title"], shed["folder"], shed["text"]) == ("My shed", "Ideas", "See [[Ideas/Compost]] and [[Compost]] and [[Compost|the heap]].")
    assert git(folder, "rev-parse", "HEAD") == was


def test_the_curator_proposes_and_cannot_move_a_note(owner, app, conn, mixed, settings):
    """The curator proposes, you decide, loam moves: its answer moves nothing, and no way to move one is open to it."""
    folder = folder_of(settings, mixed)
    was = git(folder, "rev-parse", "HEAD")
    agent = curator_of(app, owner, conn)
    given = agent.get(f"{API}/vaults/{mixed}/organise/inputs").json()["notes"]
    one = given[0]
    # what isn't a place is refused whole
    bad = agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": [{**{k: one[k] for k in ("path", "sha")}, "folder": "Elsewhere", "summary": "x"}]})
    assert bad.status_code == 422
    secret = agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": [{"path": "Diary/Secret.md", "sha": "0" * 40, "folder": "Notes", "summary": "x"}]})
    assert (secret.status_code, secret.json()["error"]["code"]) == (422, "not_offered")
    # a summary is one line, whatever is sent
    r = agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": [{"path": one["path"], "sha": one["sha"], "folder": "Concepts",
                                                                               "summary": "Two\nlines here: type: x"}]})
    assert r.status_code == 200 and r.json()["placed"] == 1, r.text
    assert conn.execute("SELECT summary FROM note_organise_place WHERE path = ?", (one["path"],)).fetchone()[0] == "Two lines here: type: x"
    # a note changed since it read it isn't kept
    stale = next(n for n in given if n["path"] == "Ideas/Compost.md")
    write_over = put(owner, mixed, "Ideas/Compost.md", "Scraps become soil. And worms.\n", stale["sha"])
    assert write_over.status_code == 200, write_over.text
    r = agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": [{"path": stale["path"], "sha": stale["sha"], "folder": "Concepts", "summary": "Soil."}]})
    assert r.json()["changed"] == ["Ideas/Compost.md"] and r.json()["placed"] == 0
    was = git(folder, "rev-parse", "HEAD")
    # nothing it may call moves a note: not a rename, not a batch, not your routes
    assert agent.patch(f"{API}/vaults/{mixed}/notes/{MINE}", json={"rename": "knowledge/Journal/2026-12-01.md"}).status_code in (403, 404, 422)
    assert agent.post(f"{UI}/vaults/{mixed}/organise", json={"head": was, "leave": []}).status_code in (401, 403)
    assert agent.post(f"{API}/vaults/{mixed}/organise", json={"head": was, "leave": []}).status_code in (403, 404, 405)
    assert agent.post(f"{API}/vaults/{mixed}/organise/back").status_code in (403, 404, 405)
    assert git(folder, "rev-parse", "HEAD") == was
    # another agent isn't the one asked
    other = bearer(app, owner.post(f"{UI}/agents/{conn.execute('SELECT id FROM agent WHERE name = ?', ('Assistant',)).fetchone()[0]}/tokens").json()["token"])
    assert other.get(f"{API}/vaults/{mixed}/organise/inputs").status_code == 404


def test_organise_moves_them_in_one_commit_and_changes_no_word(owner, app, conn, mixed, settings):
    """Criteria 1–5: the preview by folder; one unticked stays; one commit; only properties added, your own kept; links
    by name as they are, one that spells out a folder updated; two of one name never land on one path; a note changed
    after the proposal left out and listed; each note keeps its dates, also listed again from git alone."""
    folder = folder_of(settings, mixed)
    agent = curator_of(app, owner, conn)
    before = {p: read(owner, mixed, p)["body"] for p in ("Ideas/Compost.md", "Ideas/Shed.md", "Crlf.md", MINE, "Work/Plan.md")}
    dates = updated(owner, mixed)
    assert propose(agent, mixed, {"Ideas/Compost.md": "Concepts", MINE: "Journal"})["pending"] == 0
    got = state(owner, mixed)
    assert got["state"] == "ready" and got["private"] == 1 and got["relinked"] == 0  # Shed is moved itself
    by = {f["folder"]: [n["path"] for n in f["notes"]] for f in got["folders"]}
    assert by["Concepts"] == ["Ideas/Compost.md"] and by["Journal"] == [MINE]
    assert sorted(by["Notes"]) == ["Crlf.md", "Home/Plan.md", "Ideas/Shed.md"]
    assert got["left"] == [{"path": "Work/Plan.md", "why": "A note is at knowledge/Notes/Plan.md already, so it stays where it is."}]
    # changed after the proposal: left out and listed
    etag = read(owner, mixed, "Crlf.md")["etag"]
    assert put(owner, mixed, "Crlf.md", "First line.\r\nSecond line.\r\nThird.\r\n", etag).status_code == 200
    head = git(folder, "rev-parse", "HEAD")
    done = organise(owner, mixed, leave=["Home/Plan.md"])  # unticked: it stays, and the other Plan takes the place
    assert (done["moved"], done["organised"]) == (4, 4)
    assert [x["path"] for x in done["left"]] == ["Crlf.md"]
    assert git(folder, "rev-parse", "HEAD~1") == head  # one commit
    assert git(folder, "log", "-1", "--format=%s").startswith("Organise 4 notes")
    paths = {n["path"] for n in owner.get(f"{UI}/vaults/{mixed}/notes").json()["notes"]}
    assert {"knowledge/Concepts/Compost.md", "knowledge/Journal/2026-12-01.md", "knowledge/Notes/Shed.md", "knowledge/Notes/Plan.md", "Home/Plan.md", "Crlf.md"} <= paths
    assert not {"Ideas/Compost.md", MINE, "Ideas/Shed.md", "Work/Plan.md"} & paths
    compost = read(owner, mixed, "knowledge/Concepts/Compost.md")
    assert body_of(compost["body"]) == before["Ideas/Compost.md"]  # your text, byte for byte
    fm = compost["frontmatter"]
    assert (fm["title"], fm["type"], fm["summary"]) == ("Compost", "concept", "About Compost.") and fm["created"] == fm["updated"]
    shed = read(owner, mixed, "knowledge/Notes/Shed.md")
    assert (shed["frontmatter"]["title"], shed["frontmatter"]["type"]) == ("My shed", "idea")  # yours, kept
    assert body_of(shed["body"]) == "See [[knowledge/Concepts/Compost]] and [[Compost]] and [[Compost|the heap]].\n"  # only the folder's link
    assert shed["body"].startswith("---\ntitle: My shed\ntype: idea\n")  # your lines first, as they were
    assert notes.only_adds(before["Ideas/Shed.md"].replace("[[Ideas/Compost]]", "[[knowledge/Concepts/Compost]]"), shed["body"]) is None
    # each note keeps its own date, as loam lists it now and from git alone
    now = updated(owner, mixed)
    assert now["knowledge/Concepts/Compost.md"] == dates["Ideas/Compost.md"] and now["knowledge/Notes/Shed.md"] == dates["Ideas/Shed.md"]
    with closing(db.connect(settings.db_path)) as c, db.write(c):
        c.execute("UPDATE integration_source SET cursor = NULL WHERE integration_id = ?", (mixed,))
    sync(app, mixed)
    assert updated(owner, mixed) == now
    # the Changes tab shows only what was added
    sha = git(folder, "rev-parse", "HEAD").strip()
    diff = owner.get(f"{UI}/vaults/{mixed}/changes/{sha}/diff", params={"path": "knowledge/Concepts/Compost.md"}).json()
    added = [line for line in diff["diff"].splitlines() if line.startswith("+") and not line.startswith("+++")]
    assert added and all(line[1:].split(":")[0] in ("---", "title", "type", "created", "updated", "summary") for line in added), diff
    assert state(owner, mixed)["state"] == "organised"


def test_two_notes_of_one_name_and_a_note_already_there_never_land_on_one_path(owner, app, conn, mixed):
    write(owner, mixed, "knowledge/Notes/Compost.md", "---\nwritten_by: agent\n---\nThe curator's own.\n")
    agent = curator_of(app, owner, conn)
    propose(agent, mixed, {})
    left = {x["path"]: x["why"] for x in state(owner, mixed)["left"]}
    assert "Ideas/Compost.md" in left and "Work/Plan.md" in left and "Home/Plan.md" not in left
    organise(owner, mixed)
    assert read(owner, mixed, "knowledge/Notes/Compost.md")["body"].endswith("The curator's own.\n")
    assert read(owner, mixed, "Ideas/Compost.md")["body"] == "Scraps become soil.\n"


def test_put_back_keeps_your_edits_and_lists_notes_moved_or_deleted_since(owner, app, conn, mixed, settings):
    """Criterion 6: Put them back returns each note to where it was, with your edit, in one commit; a note moved or
    deleted since stays where it is now, listed."""
    folder = folder_of(settings, mixed)
    agent = curator_of(app, owner, conn)
    propose(agent, mixed, {"Ideas/Compost.md": "Concepts", MINE: "Journal"})
    organise(owner, mixed)
    dates = updated(owner, mixed)
    compost = read(owner, mixed, "knowledge/Concepts/Compost.md")
    edited = compost["body"] + "And worms.\n"
    assert put(owner, mixed, "knowledge/Concepts/Compost.md", edited, compost["etag"]).status_code == 200
    gone = read(owner, mixed, "knowledge/Notes/Crlf.md")
    assert owner.delete(f"{UI}/vaults/{mixed}/notes/knowledge/Notes/Crlf.md", params={"etag": gone["etag"]}).status_code in (200, 204)
    assert owner.patch(f"{UI}/vaults/{mixed}/notes/knowledge/Notes/Plan.md", json={"rename": "Elsewhere/Plan.md"}).status_code == 200
    got = state(owner, mixed)
    assert got["state"] == "organised" and got["back"]["notes"] == 3
    head = git(folder, "rev-parse", "HEAD")
    r = owner.post(f"{UI}/vaults/{mixed}/organise/back")
    assert r.status_code == 200, r.text
    assert r.json()["moved"] == 3 and sorted(x["path"] for x in r.json()["left"]) == ["Crlf.md", "Home/Plan.md"]
    assert git(folder, "rev-parse", "HEAD~1") == head and git(folder, "log", "-1", "--format=%s").startswith("Put back 3 notes")
    assert read(owner, mixed, "Ideas/Compost.md")["body"] == edited  # back, with your edit and the properties
    assert body_of(read(owner, mixed, "Ideas/Shed.md")["body"]) == "See [[Ideas/Compost]] and [[Compost]] and [[Compost|the heap]].\n"
    now = updated(owner, mixed)
    assert now["Ideas/Shed.md"] == dates["knowledge/Notes/Shed.md"] and now[MINE] == dates["knowledge/Journal/2026-12-01.md"]
    assert state(owner, mixed)["state"] == "back"
    assert owner.post(f"{UI}/vaults/{mixed}/organise/back").status_code == 409


def test_no_note_becomes_new_material_by_organising_or_putting_back(owner, app, conn, mixed):
    """A note from before, one the curator filed after the press and one still waiting: organised and put back, the
    first two stay dealt with and the third waits once, where it is."""
    write(owner, mixed, "Later/Filed.md", "Filed by the curator.\n")
    write(owner, mixed, "Later/Waiting.md", "Not filed yet.\n")
    job = ingest._reader_job(conn, there=False)
    filed = read(owner, mixed, "Later/Filed.md")["etag"]
    curator = conn.execute("SELECT id FROM agent WHERE name = 'Curator'").fetchone()[0]
    with db.write(conn):  # as a run's report leaves it: dealt with by its path and blob
        conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, at) VALUES (?, 7, ?, ?, 'Later/Filed.md', ?, 'filed', 'x')",
                     (job["id"], curator, mixed, filed))
    assert pending(conn) == ["Later/Waiting.md"]
    assert owner.post(f"{UI}/vaults/{mixed}/organise/ask").status_code == 200  # asked again: now they're offered too
    agent = curator_of(app, owner, conn)
    propose(agent, mixed, {"Ideas/Compost.md": "Concepts"})
    organise(owner, mixed)
    assert pending(conn) == ["knowledge/Notes/Waiting.md"]
    assert owner.post(f"{UI}/vaults/{mixed}/organise/back").status_code == 200
    assert pending(conn) == ["Later/Waiting.md"]


def test_organise_is_all_or_nothing_when_the_folder_cant_follow(owner, app, conn, mixed, settings, monkeypatch):
    """A folder that can't follow the branch (a full disk) takes it back: nothing moved, the ask still ready, and it
    organises once it can."""
    from loam.integrations import core
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {})
    head, files = state(owner, mixed)["head"], sorted(git(folder, "ls-files").split("\n"))
    real, hard = vault.Repo.git, []

    def git_(self, *args, **kw):
        if args[:3] == ("reset", "-q", "--hard"):
            hard.append(1)
            if len(hard) == 2:  # the batch's own, after the settling a write begins with
                raise core.IntegrationError("the folder in loam's data: git reset failed (no space left)")
        return real(self, *args, **kw)
    monkeypatch.setattr(vault.Repo, "git", git_)
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    monkeypatch.setattr(vault.Repo, "git", real)
    assert r.status_code == 422 and "nothing was changed" in r.json()["error"]["message"], r.text
    assert git(folder, "rev-parse", "HEAD").strip() == head and sorted(git(folder, "ls-files").split("\n")) == files
    assert git(folder, "status", "--porcelain", "--untracked-files=all") == ""
    assert state(owner, mixed)["state"] == "ready"
    assert organise(owner, mixed)["moved"] > 0


def test_a_stale_preview_moves_nothing(owner, app, conn, mixed):
    propose(curator_of(app, owner, conn), mixed, {})
    head = state(owner, mixed)["head"]
    write(owner, mixed, "After.md", "Written after the preview.\n")
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "changed")


def test_with_properties_adds_only_what_is_missing_and_never_a_second_line():
    """Each kind of top: none, yours, a byte-order mark, \\r\\n, a --- that isn't one, a property with no value."""
    props = {"title": "A: b", "type": "note", "summary": 'Says "this" # not a comment'}
    assert notes_organise.with_properties("Text.\n", props) == '---\ntitle: "A: b"\ntype: "note"\nsummary: "Says \\"this\\" # not a comment"\n---\nText.\n'
    assert notes_organise.with_properties("﻿---\ntype: idea\n---\nT\n", props).startswith('﻿---\ntype: idea\ntitle: "A: b"\nsummary:')
    crlf = notes_organise.with_properties("---\r\ntitle: Mine\r\n---\r\nT\r\n", props)
    assert crlf == '---\r\ntitle: Mine\r\ntype: "note"\r\nsummary: "Says \\"this\\" # not a comment"\r\n---\r\nT\r\n'
    assert notes_organise.with_properties("Line one.\r\nTwo.\r\n", {"type": "note"}) == '---\r\ntype: "note"\r\n---\r\nLine one.\r\nTwo.\r\n'
    assert notes_organise.with_properties("---\nnot: [yaml\n---\nT\n", props) is None
    blank = notes_organise.with_properties("---\nsummary:\n---\nT\n", props)
    assert vault.frontmatter(blank)[0]["summary"] is None  # yours, as it is: no second line
    assert notes_organise.with_properties("---\n\nA rule, then text.\n", props) is None  # no end to it: not properties


def test_the_tools_are_the_curators_and_listed(owner, app, conn, mixed):
    from loam import mcp
    names = {t.name: t for t in mcp.TOOLS}
    assert names["organise_inputs"].scope == "notes" and names["propose_places"].scope == "notes"
    agent = curator_of(app, owner, conn)
    listed = agent.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).json()["result"]["tools"]
    assert {"organise_inputs", "propose_places"} <= {t["name"] for t in listed}
    called = agent.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "organise_inputs", "arguments": {"vault_id": mixed}}})
    assert json.loads(called.json()["result"]["content"][0]["text"])["pending"] == 6
    drive(app, app.state.scheduler.wait_idle())
