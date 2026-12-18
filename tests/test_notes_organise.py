"""Organise my notes (#94, loam.notes_organise): the curator proposes a place in the wiki for each of the notes you had
before it was intelligent, you decide, and loam moves them in one commit, adding only the properties the index needs
that they lack; Put them back reverses it, keeping what you changed since. No note becomes new material by either, and
each keeps its own dates. Every note and name is made up."""

import json
import subprocess
from contextlib import closing

import pytest

from fake_vault import REAL_GIT, git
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
OLD = "2026-10-01"  # the day the notes committed by `backdated` last changed


def backdated(app, settings, base: int, files: dict[str, str]) -> None:
    """Notes committed in the base's folder as if on OLD, as a note of weeks ago is, then synced."""
    folder = folder_of(settings, base)
    for path, text in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    when = f"{OLD}T09:00:00+00:00"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "loam (me)", "GIT_AUTHOR_EMAIL": "loam@localhost",
           "GIT_COMMITTER_NAME": "loam (me)", "GIT_COMMITTER_EMAIL": "loam@localhost", "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    for args in (("add", "-A"), ("commit", "-q", "-m", "Weeks ago")):
        subprocess.run([REAL_GIT, *args], cwd=folder, check=True, capture_output=True, env=env)
    sync(app, base)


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
def mixed(owner, app, settings, ready) -> int:
    """`ready`'s base with notes of every kind, some linked, one with properties of its own, one #private, two of weeks
    ago, then made intelligent."""
    write(owner, ready, "Ideas/Compost.md", "Scraps become soil.\n")
    write(owner, ready, "Ideas/Shed.md", "---\ntitle: My shed\ntype: idea\n---\nSee [[Ideas/Compost]] and [[Compost]] and [[Compost|the heap]].\n")
    backdated(app, settings, ready, {"Work/Plan.md": "The work plan, after [[Ideas/Compost]].\n", "Old/Garden.md": "Beds by the wall.\n"})
    write(owner, ready, "Home/Plan.md", "The home plan.\n")
    write(owner, ready, "Diary/Secret.md", "Mine alone, by [[Ideas/Compost]]. #private\n")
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
    assert (got["state"], got["placed"], got["offered"]) == ("asking", 0, 7)
    agent = curator_of(app, owner, conn)
    given = agent.get(f"{API}/vaults/{mixed}/organise/inputs").json()
    assert sorted(n["path"] for n in given["notes"]) == ["Crlf.md", MINE, "Home/Plan.md", "Ideas/Compost.md", "Ideas/Shed.md", "Old/Garden.md", "Work/Plan.md"]
    assert given["pending"] == 7 and given["folders"] == list(notes_organise.FOLDERS)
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
    by name as they are, one that spells out a folder updated, in notes that stay too; two of one name never land on one
    path, an unticked one keeping its place; a note changed after the proposal left out and listed; each note keeps its
    dates, also listed again from git alone; none becomes new material."""
    folder = folder_of(settings, mixed)
    agent = curator_of(app, owner, conn)
    before = {p: read(owner, mixed, p)["body"] for p in ("Ideas/Compost.md", "Ideas/Shed.md", "Crlf.md", MINE, "Work/Plan.md")}
    dates = updated(owner, mixed)
    assert dates["Old/Garden.md"].startswith(OLD) and dates["Work/Plan.md"].startswith(OLD)
    assert propose(agent, mixed, {"Ideas/Compost.md": "Concepts", MINE: "Journal"})["pending"] == 0
    got = state(owner, mixed)
    assert got["state"] == "ready" and got["private"] == 1 and got["relinked"] == 2  # Work's Plan and the #private one; Shed moves itself
    by = {f["folder"]: [n["path"] for n in f["notes"]] for f in got["folders"]}
    assert by["Concepts"] == ["Ideas/Compost.md"] and by["Journal"] == [MINE]
    assert sorted(by["Notes"]) == ["Crlf.md", "Home/Plan.md", "Ideas/Shed.md", "Old/Garden.md"]
    assert got["left"] == [{"path": "Work/Plan.md", "why": "A note is at knowledge/Notes/Plan.md already, so it stays where it is."}]
    # a place given is final: the curator can't change what you looked at
    again = agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": [
        {"path": "Ideas/Compost.md", "sha": dates and read(owner, mixed, "Ideas/Compost.md")["etag"], "folder": "People", "summary": "Other."}]})
    assert again.json()["placed"] == 0 and state(owner, mixed)["folders"] == got["folders"]
    # changed after the proposal: left out and listed
    etag = read(owner, mixed, "Crlf.md")["etag"]
    assert put(owner, mixed, "Crlf.md", "First line.\r\nSecond line.\r\nThird.\r\n", etag).status_code == 200
    head = git(folder, "rev-parse", "HEAD")
    done = organise(owner, mixed, leave=["Home/Plan.md"])  # unticked: it stays, and keeps its place from the other Plan
    assert (done["moved"], done["organised"]) == (4, 4)
    assert [x["path"] for x in done["left"]] == ["Crlf.md", "Work/Plan.md"]
    assert git(folder, "rev-parse", "HEAD~1") == head  # one commit
    assert git(folder, "log", "-1", "--format=%s").strip() == "Organise 4 notes"
    log = conn.execute("SELECT message FROM integration_log WHERE integration_id = ? ORDER BY id DESC LIMIT 1", (mixed,)).fetchone()[0]
    assert log.endswith("Organise 4 notes")  # the moves are in the commit, not the log
    paths = {n["path"] for n in owner.get(f"{UI}/vaults/{mixed}/notes").json()["notes"]}
    assert {"knowledge/Concepts/Compost.md", "knowledge/Journal/2026-12-01.md", "knowledge/Notes/Shed.md", "knowledge/Notes/Garden.md",
            "Home/Plan.md", "Work/Plan.md", "Crlf.md"} <= paths
    assert not {"Ideas/Compost.md", MINE, "Ideas/Shed.md", "Old/Garden.md", "knowledge/Notes/Plan.md"} & paths
    compost = read(owner, mixed, "knowledge/Concepts/Compost.md")
    assert body_of(compost["body"]) == before["Ideas/Compost.md"]  # your text, byte for byte
    fm = compost["frontmatter"]
    assert (fm["title"], fm["type"], fm["summary"]) == ("Compost", "concept", "About Compost.")
    garden = read(owner, mixed, "knowledge/Notes/Garden.md")["frontmatter"]
    assert (garden["created"], garden["updated"]) == (OLD, OLD)  # from its history, not today
    shed = read(owner, mixed, "knowledge/Notes/Shed.md")
    assert (shed["frontmatter"]["title"], shed["frontmatter"]["type"]) == ("My shed", "idea")  # yours, kept
    assert body_of(shed["body"]) == "See [[knowledge/Concepts/Compost]] and [[Compost]] and [[Compost|the heap]].\n"  # only the folder's link
    assert shed["body"].startswith("---\ntitle: My shed\ntype: idea\n")  # your lines first, as they were
    assert notes.only_adds(before["Ideas/Shed.md"].replace("[[Ideas/Compost]]", "[[knowledge/Concepts/Compost]]"), shed["body"]) is None
    # a note that stays, written over: only its link to the moved one changed
    assert read(owner, mixed, "Work/Plan.md")["body"] == "The work plan, after [[knowledge/Concepts/Compost]].\n"
    assert read(owner, mixed, "Diary/Secret.md")["body"] == "Mine alone, by [[knowledge/Concepts/Compost]]. #private\n"
    # each note keeps its own date, as loam lists it now and from git alone
    now = updated(owner, mixed)
    assert now["knowledge/Notes/Garden.md"].startswith(OLD) and now["Work/Plan.md"].startswith(OLD)
    with closing(db.connect(settings.db_path)) as c, db.write(c):
        c.execute("UPDATE integration_source SET cursor = NULL WHERE integration_id = ?", (mixed,))
    sync(app, mixed)
    touched = ["knowledge/Concepts/Compost.md", "knowledge/Journal/2026-12-01.md", "knowledge/Notes/Shed.md", "knowledge/Notes/Garden.md", "Work/Plan.md"]
    assert {p: updated(owner, mixed)[p] for p in touched} == {p: now[p] for p in touched}  # a note written by the API has its write's clock till then
    assert pending(conn) == ["Crlf.md"]  # only your edit is new material: nothing moved, given properties or relinked
    # the Changes tab shows only what was added
    sha = git(folder, "rev-parse", "HEAD").strip()
    diff = owner.get(f"{UI}/vaults/{mixed}/changes/{sha}/diff", params={"path": "knowledge/Concepts/Compost.md"}).json()
    added = [line for line in diff["diff"].splitlines() if line.startswith("+") and not line.startswith("+++")]
    assert added and all(line[1:].split(":")[0] in ("---", "title", "type", "created", "updated", "summary") for line in added), diff
    assert not [line for line in diff["diff"].splitlines() if line.startswith("-") and not line.startswith("---")]
    assert state(owner, mixed)["state"] == "organised"


def test_the_index_lists_the_notes_organised(owner, app, conn, mixed):
    """Criterion 5: the index loam keeps lists the moved notes, by their summaries, at the scheduler's tick."""
    from test_vault_index import tick
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    organise(owner, mixed)
    tick(owner.app)
    tick(owner.app)
    index = read(owner, mixed, "knowledge/index.md")["body"]
    assert "[[Compost]]" in index and "About Compost." in index and "About My shed." in index
    assert pending(conn) == []


def test_the_curators_pages_fit_its_budget_and_drain(owner, app, conn, ready, settings):
    """Hundreds of notes with long first lines: each answer within the budget, and placing them drains it."""
    from loam.http import ANSWER_MAX, answer_size
    backdated(app, settings, ready, {f"Many/Note {i:03}.md": f"{'Words of a long first line. ' * 12}{i}\n" for i in range(300)})
    assert press(owner, ready).status_code == 200
    agent = curator_of(app, owner, conn)
    pages = 0
    while (given := agent.get(f"{API}/vaults/{ready}/organise/inputs").json())["notes"]:
        assert answer_size(given) <= ANSWER_MAX and len(given["notes"]) < given["pending"] or given["pending"] == len(given["notes"])
        places = [{"path": n["path"], "sha": n["sha"], "folder": "Notes", "summary": "x" * 300} for n in given["notes"]][:200]
        r = agent.post(f"{API}/vaults/{ready}/organise/places", json={"places": places})
        assert r.status_code == 200 and answer_size(r.json()) <= ANSWER_MAX
        pages += 1
    assert given["pending"] == 0 and pages > 1 and state(owner, ready)["state"] == "ready"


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
    assert got["state"] == "organised" and got["back"]["notes"] == 4
    head = git(folder, "rev-parse", "HEAD")
    r = owner.post(f"{UI}/vaults/{mixed}/organise/back")
    assert r.status_code == 200, r.text
    assert r.json()["moved"] == 4 and sorted(x["path"] for x in r.json()["left"]) == ["Crlf.md", "Home/Plan.md"]
    assert git(folder, "rev-parse", "HEAD~1") == head and git(folder, "log", "-1", "--format=%s").strip() == "Put back 4 notes"
    assert read(owner, mixed, "Work/Plan.md")["body"] == "The work plan, after [[Ideas/Compost]].\n"  # its link as it was
    assert read(owner, mixed, "Old/Garden.md")["frontmatter"]["updated"] == OLD
    assert read(owner, mixed, "Ideas/Compost.md")["body"] == edited  # back, with your edit and the properties
    assert body_of(read(owner, mixed, "Ideas/Shed.md")["body"]) == "See [[Ideas/Compost]] and [[Compost]] and [[Compost|the heap]].\n"
    now = updated(owner, mixed)
    assert now["Ideas/Shed.md"] == dates["knowledge/Notes/Shed.md"] and now[MINE] == dates["knowledge/Journal/2026-12-01.md"]
    assert now["Old/Garden.md"].startswith(OLD) and now["Work/Plan.md"].startswith(OLD)
    assert pending(conn) == ["Ideas/Compost.md"]  # your edit is new material; nothing else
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
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    head, files = state(owner, mixed)["head"], sorted(git(folder, "ls-files").split("\n"))
    real, hard = vault.Repo.git, []

    def git_(self, *args, **kw):
        if args[:3] == ("reset", "-q", "--hard"):
            hard.append(1)
            if len(hard) == 2:  # the batch's own, after the settling a write begins with
                (folder / "knowledge" / "Concepts").mkdir(parents=True, exist_ok=True)
                (folder / "knowledge" / "Concepts" / "Compost.md").write_text("half")  # what git wrote before it failed
                (folder / "Work" / "Plan.md").write_text("half")  # over a note it writes over
                raise core.IntegrationError("the folder in loam's data: git reset failed (no space left)")
        return real(self, *args, **kw)
    monkeypatch.setattr(vault.Repo, "git", git_)
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    monkeypatch.setattr(vault.Repo, "git", real)
    assert r.status_code == 422 and "nothing was changed" in r.json()["error"]["message"], r.text
    assert git(folder, "rev-parse", "HEAD").strip() == head and sorted(git(folder, "ls-files").split("\n")) == files
    assert git(folder, "status", "--porcelain", "--untracked-files=all") == ""
    assert (folder / "Work" / "Plan.md").read_text() == "The work plan, after [[Ideas/Compost]].\n"
    assert not (folder / "knowledge" / "Concepts").exists()
    assert conn.execute("SELECT count(*) FROM note_log WHERE vault_id = ? AND path_before IS NOT NULL", (mixed,)).fetchone()[0] == 0  # nor its rows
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
    assert json.loads(called.json()["result"]["content"][0]["text"])["pending"] == 7
    drive(app, app.state.scheduler.wait_idle())


# --- the review's fixes -------------------------------------------------------------------------------------------------


def unplanned(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT source, key, title, state FROM unplanned WHERE key LIKE 'organise:%' ORDER BY id")]


@pytest.mark.parametrize("how", ["failure", "crash"])
def test_a_commit_whose_database_write_never_happened_is_still_organised(owner, app, conn, mixed, settings, monkeypatch, how):
    """Stopped after the branch moved, before loam stored it (an error, or loam dying): nothing becomes new material, and
    the next look finds the commit, so it's organised and Put back works."""
    from loam.integrations import core
    from loam.integrations import store
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    head = state(owner, mixed)["head"]
    if how == "failure":
        def failed(*args, **kw):
            raise core.IntegrationError("the disk went away")
        monkeypatch.setattr(vault.Vault, "_recorded", staticmethod(failed))
        r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
        assert r.status_code == 502, r.text
    else:
        def died(*args, **kw):
            raise RuntimeError("loam stopped here")
        monkeypatch.setattr(store, "store_cursor", died)
        with pytest.raises(RuntimeError):
            owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    monkeypatch.undo()
    assert git(folder, "rev-parse", "HEAD~1").strip() == head  # the commit landed
    assert conn.execute("SELECT commit_sha FROM note_organise").fetchone()[0] is None  # and loam didn't store it
    sync(app, mixed)
    assert pending(conn) == []  # by the rows written before the commit, not by the look that follows
    assert unplanned(conn) != []  # the proposal's entry, still there
    got = state(owner, mixed)
    assert got["state"] == "organised" and got["organised"]["commit"] == git(folder, "rev-parse", "HEAD").strip()
    shas = {r[0] for r in conn.execute("SELECT commit_sha FROM note_log WHERE path_before IS NOT NULL")}
    assert shas == {got["organised"]["commit"]} and unplanned(conn) == []
    # Put back, stopped the same way: it's back all the same
    organised = git(folder, "rev-parse", "HEAD").strip()
    if how == "failure":
        monkeypatch.setattr(vault.Vault, "_recorded", staticmethod(failed))
        assert owner.post(f"{UI}/vaults/{mixed}/organise/back").status_code == 502
    else:
        monkeypatch.setattr(store, "store_cursor", died)
        with pytest.raises(RuntimeError):
            owner.post(f"{UI}/vaults/{mixed}/organise/back")
    monkeypatch.undo()
    assert git(folder, "rev-parse", "HEAD~1").strip() == organised and git(folder, "log", "-1", "--format=%s").startswith("Put back ")
    sync(app, mixed)
    assert pending(conn) == []
    assert state(owner, mixed)["state"] == "back"
    assert conn.execute("SELECT back_sha FROM note_organise").fetchone()[0] == git(folder, "rev-parse", "HEAD").strip()
    assert conn.execute("SELECT count(*) FROM note_log WHERE commit_sha LIKE 'back:%' OR commit_sha LIKE 'organise:%'").fetchone()[0] == 0


def test_a_batch_that_cant_date_its_notes_writes_nothing(owner, app, conn, mixed, settings, monkeypatch):
    """The notes' dates are read before the branch moves: failing there, nothing is written."""
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {})
    head = state(owner, mixed)["head"]
    real = vault.Repo.committed

    def committed(self, paths, since, at="HEAD", oldest=False):
        if at != "HEAD":
            raise vault.IntegrationError("git log failed")
        return real(self, paths, since, at, oldest)
    monkeypatch.setattr(vault.Repo, "committed", committed)
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    monkeypatch.undo()
    assert r.status_code == 502, r.text
    assert git(folder, "rev-parse", "HEAD").strip() == head and state(owner, mixed)["state"] == "ready"
    assert conn.execute("SELECT count(*) FROM note_log WHERE path_before IS NOT NULL OR commit_sha LIKE 'organise%'").fetchone()[0] == 0
    assert organise(owner, mixed)["moved"] > 0


def test_put_back_when_every_moved_note_is_gone_ends_it(owner, app, conn, mixed):
    """Nothing left to move back: put back all the same, so you can ask again."""
    propose(curator_of(app, owner, conn), mixed, {})
    organise(owner, mixed)
    moved = [n["path"] for n in owner.get(f"{UI}/vaults/{mixed}/notes").json()["notes"] if n["path"].startswith("knowledge/Notes/")]
    assert moved
    for path in moved:
        assert owner.delete(f"{UI}/vaults/{mixed}/notes/{path}", params={"etag": read(owner, mixed, path)["etag"]}).status_code in (200, 204)
    r = owner.post(f"{UI}/vaults/{mixed}/organise/back")
    assert r.status_code == 200 and r.json()["moved"] == 0 and len(r.json()["left"]) == len(moved), r.text
    assert state(owner, mixed)["state"] == "back"
    assert owner.post(f"{UI}/vaults/{mixed}/organise/ask").status_code == 200


def test_a_note_made_private_after_the_ask_doesnt_hold_the_proposal_and_you_are_told(owner, app, conn, mixed):
    """The proposal is ready once every note still offered has a place: one made #private since isn't waited for, nor
    given to the curator. Ready, your Inbox says so; organising, or asking again, takes it away."""
    agent = curator_of(app, owner, conn)
    propose(agent, mixed, {})
    row = conn.execute("SELECT id FROM note_organise").fetchone()[0]
    assert unplanned(conn) == [{"source": "notes", "key": f"organise:{mixed}/{row}", "title": "The places for your notes are ready: look at them on the Notes page",
                                "state": "open"}]
    assert owner.post(f"{UI}/vaults/{mixed}/organise/ask").status_code == 200  # asked again: the old one goes
    assert unplanned(conn) == []
    given = agent.get(f"{API}/vaults/{mixed}/organise/inputs").json()["notes"]
    places = [{"path": n["path"], "sha": n["sha"], "folder": "Notes", "summary": "x"} for n in given if n["path"] != "Home/Plan.md"]
    assert agent.post(f"{API}/vaults/{mixed}/organise/places", json={"places": places}).json()["pending"] == 1
    assert state(owner, mixed)["state"] == "asking" and unplanned(conn) == []
    assert put(owner, mixed, "Home/Plan.md", "The home plan. #private\n", read(owner, mixed, "Home/Plan.md")["etag"]).status_code == 200
    assert state(owner, mixed)["state"] == "ready"
    again = agent.get(f"{API}/vaults/{mixed}/organise/inputs").json()
    assert (again["pending"], again["notes"]) == (0, [])
    assert [e["key"] for e in unplanned(conn)] == [f"organise:{mixed}/{row + 1}"]
    organise(owner, mixed)
    assert unplanned(conn) == []


def test_put_back_leaves_a_note_whose_old_place_is_taken(owner, app, conn, mixed):
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    organise(owner, mixed)
    write(owner, mixed, "Ideas/Compost.md", "A new note where the old one was.\n")
    write(owner, mixed, "Ideas/SHED.md", "Another, of the same name but its case.\n")
    r = owner.post(f"{UI}/vaults/{mixed}/organise/back")
    assert r.status_code == 200, r.text
    left = {x["path"]: x["why"] for x in r.json()["left"]}
    assert left == {"Ideas/Compost.md": "A note is at Ideas/Compost.md now, so it stays at knowledge/Concepts/Compost.md.",
                    "Ideas/Shed.md": "A note is at Ideas/SHED.md now, so it stays at knowledge/Notes/Shed.md."}
    assert r.json()["moved"] > 0
    assert read(owner, mixed, "Ideas/Compost.md")["body"] == "A new note where the old one was.\n"
    assert read(owner, mixed, "knowledge/Concepts/Compost.md")["body"].endswith("Scraps become soil.\n")
    assert read(owner, mixed, "Old/Garden.md")["body"].endswith("Beds by the wall.\n")  # the others went back


@pytest.mark.parametrize("bad", ["not there", "not a note", "taken out"])
def test_a_batch_writes_over_only_notes_that_are_there(owner, app, conn, mixed, settings, monkeypatch, bad):
    """`over` lets the batch write over a note there, and nothing else: no new path past its checks, no other file, and
    no deletion."""
    backdated(app, settings, mixed, {"Attachments/pic.png": "not really a picture"})
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {})
    head = state(owner, mixed)["head"]
    real = notes_organise.plan

    def plan(*args, **kw):
        out = real(*args, **kw)
        path, content = {"not there": ("New/Outside.md", b"x"), "not a note": ("Attachments/pic.png", b"x"), "taken out": ("Home/Plan.md", None)}[bad]
        out.files[path] = content
        out.over.add(path)
        return out
    monkeypatch.setattr(notes_organise, "plan", plan)
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    assert r.status_code == 422 and "to write over" in r.json()["error"]["message"], r.text
    assert git(folder, "rev-parse", "HEAD").strip() == head


def test_with_properties_knows_a_property_by_any_case():
    assert notes_organise.with_properties("---\nTitle: Mine\nTYPE: idea\n---\nT\n", {"title": "x", "type": "note", "summary": "S"}) == \
        '---\nTitle: Mine\nTYPE: idea\nsummary: "S"\n---\nT\n'
    assert notes_organise.with_properties("---\n1: one\n---\nT\n", {"title": "x"}) == '---\n1: one\ntitle: "x"\n---\nT\n'


def test_links_in_code_are_never_rewritten():
    """Code is your words as they are: inline code of any number of backticks, a fence of more than three, one in a
    quote; a link outside them follows."""
    text = ("See `[[Ideas/X]]` and ``a [[Ideas/X]] b`` and [[Ideas/X]].\n"
            "````\n```\n[[Ideas/X]]\n```\n[[Ideas/X]]\n````\n"
            "> ```\n> [[Ideas/X]]\n> ```\n"
            "~~~\n[[Ideas/X]]\n~~~\n"
            "After: [[Ideas/X|it]]\n")
    out = vault.relink(text, lambda link: "New/X" if link == "Ideas/X" else None)
    assert out == text.replace("and [[Ideas/X]].", "and [[New/X]].").replace("[[Ideas/X|it]]", "[[New/X|it]]")


def test_rows_of_a_batch_refused_under_the_lock_never_stay(owner, app, conn, mixed, settings, monkeypatch):
    """A write landed between the preview's plan and the lock: refused, nothing written, and no row of it left to be
    taken for the next attempt's."""
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {})
    head = state(owner, mixed)["head"]
    real = notes_organise.plan

    def late(*a, **kw):
        made = real(*a, **kw)
        git(folder, "commit", "-q", "--allow-empty", "-m", "a write meanwhile")
        return made
    monkeypatch.setattr(notes_organise, "plan", late)
    r = owner.post(f"{UI}/vaults/{mixed}/organise", json={"head": head, "leave": []})
    monkeypatch.undo()
    assert r.status_code == 422 and "changed since this was planned" in r.json()["error"]["message"], r.text
    assert conn.execute("SELECT count(*) FROM note_log WHERE path_before IS NOT NULL OR commit_sha LIKE 'organise:%'").fetchone()[0] == 0
    sync(app, mixed)
    done = organise(owner, mixed)
    assert conn.execute("SELECT count(*) FROM note_log WHERE path_before IS NOT NULL").fetchone()[0] == done["moved"]


@pytest.mark.parametrize("kind", ["organise", "back"])
def test_a_commit_a_look_stored_before_the_branch_went_back_is_taken_out(owner, app, conn, mixed, settings, monkeypatch, kind):
    """A look between the branch moving and a folder that can't follow stores the commit it finds; the branch goes back,
    and so does the ask: nothing moved, so it's as it was, your Inbox entry too."""
    from loam.integrations import core
    folder = folder_of(settings, mixed)
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    if kind == "back":
        organise(owner, mixed)
    head, want = git(folder, "rev-parse", "HEAD").strip(), state(owner, mixed)["state"]
    entries = unplanned(conn)
    real, hard = vault.Repo.git, []

    def git_(self, *args, **kw):
        if args[:3] == ("reset", "-q", "--hard"):
            hard.append(1)
            if len(hard) == 2:  # the batch's own: a look first, then the folder fails
                with closing(db.connect(settings.db_path)) as c:
                    notes_organise._landed(c, self, c.execute("SELECT * FROM note_organise").fetchone())
                    assert c.execute("SELECT commit_sha, back_sha FROM note_organise").fetchone()[kind == "back"] is not None  # it found it
                raise core.IntegrationError("the folder in loam's data: git reset failed (no space left)")
        return real(self, *args, **kw)
    monkeypatch.setattr(vault.Repo, "git", git_)
    path = f"{UI}/vaults/{mixed}/organise" + ("/back" if kind == "back" else "")
    r = owner.post(path, json={"head": head, "leave": []}) if kind == "organise" else owner.post(path)
    monkeypatch.undo()
    assert r.status_code == 422, r.text
    assert git(folder, "rev-parse", "HEAD").strip() == head
    assert state(owner, mixed)["state"] == want and unplanned(conn) == entries
    waiting = {r[0] for r in conn.execute("SELECT commit_sha FROM note_log WHERE path_before IS NOT NULL AND commit_sha NOT IN"
                                          " (SELECT commit_sha FROM note_organise WHERE commit_sha IS NOT NULL)")}
    assert waiting == {f"{kind}:{conn.execute('SELECT id FROM note_organise').fetchone()[0]}"}  # its rows wait, as before it was stored
    r = owner.post(path, json={"head": head, "leave": []}) if kind == "organise" else owner.post(path)
    assert r.status_code == 200 and r.json()["moved"] > 0, r.text


def test_a_git_error_asking_whether_the_branch_has_the_commit_changes_nothing(owner, app, conn, mixed, monkeypatch):
    """Only git's "no" (exit 1) takes a commit out: an error (exit 128) leaves the ask and its rows as they are."""
    propose(curator_of(app, owner, conn), mixed, {"Ideas/Compost.md": "Concepts"})
    organise(owner, mixed)
    rows = conn.execute("SELECT id, commit_sha FROM note_log WHERE path_before IS NOT NULL ORDER BY id").fetchall()
    real = vault.Repo.git

    def git_(self, *args, **kw):
        if args[:2] == ("merge-base", "--is-ancestor"):
            return subprocess.CompletedProcess(args, 128, b"", b"fatal: bad object")
        return real(self, *args, **kw)
    monkeypatch.setattr(vault.Repo, "git", git_)
    assert state(owner, mixed)["state"] == "organised"
    monkeypatch.undo()
    assert conn.execute("SELECT id, commit_sha FROM note_log WHERE path_before IS NOT NULL ORDER BY id").fetchall() == rows
    assert pending(conn) == []
