"""Agents only add to your notes (#92, ADR 0019's amendment). In a notes base kept in loam, a note an agent writes is
marked `written_by: agent`, which no agent adds or removes later. To any other note an agent only adds: properties at its
top, and lines at its end or in the sections it ends with, whatever its instructions say. Only your writing is new
material for the ingest, the curator's additions never bring a note back, and the weekly lint asks of your notes only
what an agent can do. A git vault keeps its rules. Every note here is made up."""

from datetime import date

import pytest

from fake_vault import VaultRemote, git
from test_integrations import sync
from test_mcp import run_as
from test_notes import connect, edit, make, orchestrator, setup  # noqa: F401  (fixtures)
from test_notes_backup import start
from test_vault_local import add, conn, folder_of, head, put  # noqa: F401  (a notes base kept in loam)
from loam import backups, cli, lint, notes, vault_lint
from loam.http import ApiError

API, UI = "/api/v1", "/ui/api"
RESULTING, DAILY, BASE = "Wiki/Concepts/Resulting.md", "Daily/2026-12-01.md", "Wiki/Concepts/Base rates.md"
YOURS = ("---\ntitle: Resulting\ntype: concept\ntags: [decisions]\nsummary:\ncreated: 2026-09-01\nupdated: 2026-10-20\n---\n"
         "Judging a decision by its outcome.\n\nA second thought.\n### Related to\n- [[Decision log]]\n\n### Tags\n#decisions\n")


# --- the rule, as plain code ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("before", "after"), [
    (YOURS, YOURS + "A line at its end.\n"),
    (YOURS, YOURS.replace("- [[Decision log]]\n", "- [[Decision log]]\n- [[Base rates]]\n")),  # in a section it ends with
    (YOURS, YOURS.replace("A second thought.\n", "A second thought.\n\nBelow the text, above its closing sections.\n")),
    (YOURS, YOURS.replace("A second thought.\n", "A second thought.\n\n```\ncode, closed\n```\n<!-- a comment, closed -->\n")),
    (YOURS, YOURS + "\n### Source\n- A made-up book\n"),
    (YOURS, YOURS.replace("updated: 2026-10-20", "updated: 2026-12-18")),  # the one property that changes
    (YOURS, YOURS.replace("summary:", "summary: Judging by outcomes")),  # an empty one filled
    (YOURS, YOURS.replace("updated: 2026-10-20\n", "updated: 2026-10-20\naliases: [Outcome bias]\n")),  # a new one
    (YOURS, YOURS.replace("title: Resulting\n", "title: Resulting\naliases: [Outcome bias]\n")),  # anywhere among them
    (YOURS, YOURS.replace("title: Resulting\n", "title: Resulting\naliases: [Outcome bias]\n")),  # anywhere among them
    (YOURS.replace("\n", "\r\n"), YOURS.replace("\n", "\r\n") + "Added with a bare line break.\n"),  # a new line ends as it may
    ("No line break at its end.", "No line break at its end.\n\nAdded.\n"),  # as an append adds it
    ("# Log\n## [2026-10-20] ingest | A\n", "# Log\n## [2026-10-20] ingest | A\n## [2026-12-18] ingest | B\n"),  # a block of its own
    ("- [[A]] (concept)\n", "- [[A]] (concept)\n- [[B]] (concept): a new note\n"),  # an index kept by hand
    ("Text.\n", "Text.\n> A quote.\n"),
    ("Plain text, no properties.\n", "---\ntitle: Plain\n---\nPlain text, no properties.\n"),  # properties given to a note with none
    ("\n\nAfter blank lines.\n", "---\ntitle: Plain\n---\n\n\nAfter blank lines.\n"),
    ("---\ntitle: Only properties\n---\n", "---\ntitle: Only properties\n---\nNow with a line.\n"),
    ("---\ntitle: Only properties\n---", "---\ntitle: Only properties\n---\nNow with a line.\n"),
    ("---\n---\nEmpty properties.\n", "---\ntitle: Given\n---\nEmpty properties.\n"),
    ("", "Anything.\n"),
    ("---\ntitle: [unread\n---\nText.\n", "---\ntitle: [unread\n---\nText.\n\nAdded.\n"),  # a frontmatter that doesn't read is text
    ("\ufeffText.\n", "\ufeffText.\n\nAdded.\n"),
])
def test_what_an_agent_may_add_to_your_note(before, after):
    assert notes.only_adds(before, after) is None


@pytest.mark.parametrize(("before", "after", "said"), [
    (YOURS, YOURS.replace("Judging a decision", "Judging a call"), 'their line "Judging a decision by its outcome." would change or go'),
    (YOURS, YOURS.replace("\nA second thought.", ""), 'their line "A second thought." would change or go'),
    (YOURS, YOURS.replace("A second thought.\n", "Inserted.\nA second thought.\n"), 'a line would come before "A second thought."'),
    (YOURS, YOURS.replace("Judging a decision by its outcome.\n\nA second thought.", "A second thought.\n\nJudging a decision by its outcome."),
     'a line would come before "Judging a decision by its outcome."'),  # moved
    (YOURS, YOURS.replace("- [[Decision log]]\n", ""), 'their line "- [[Decision log]]" would change, go or move'),  # in a closing section
    (YOURS, YOURS.replace("### Related to\n- [[Decision log]]\n\n### Tags\n#decisions\n", "### Tags\n#decisions\n### Related to\n- [[Decision log]]\n"),
     "would change, go or move"),
    (YOURS, YOURS.replace("by its outcome.", "by its outcome. "), "would change or go"),  # a space
    ("Text.\nMore.\n", "Text.\r\nMore.\r\n", 'their line "Text." would end otherwise'),  # a line's end
    (YOURS, YOURS.replace("\n", "\r\n"), 'its frontmatter\'s line "title: Resulting" would change or go'),
    (YOURS.replace("\n", "\r\n"), YOURS.replace("\n", "\r\n").replace("### Related to\r\n", "### Related to\n- [[Base rates]]\r\n"),
     "would end otherwise: keep each line's end as it is (its lines end with \\r\\n"),
    (YOURS, YOURS.rstrip("\n"), 'their line "#decisions" would end otherwise'),  # the last line break
    # its frontmatter: every line stays, a comment and a property with no value too; a value keeps its type
    (YOURS, YOURS.replace("tags: [decisions]", "tags: [decisions, poker]"), 'its frontmatter\'s line "tags: [decisions]" would change or go'),
    (YOURS, YOURS.replace("title: Resulting\n", ""), 'its frontmatter\'s line "title: Resulting" would change or go'),
    (YOURS, YOURS.replace("summary:\n", ""), 'its frontmatter\'s line "summary:" would change or go'),
    ("---\ntitle: A  # mine\n# why\n---\nX\n", "---\ntitle: A  # mine\n---\nX\n", 'its frontmatter\'s line "# why" would change or go'),
    ("---\ndone: true\n---\nX\n", "---\ndone: 1\n---\nX\n", 'its frontmatter\'s line "done: true" would change or go'),
    ("---\ndone: true\n---\nX\n", "---\ndone: true\ndone: 1\n---\nX\n", "its property done would change"),
    ("---\nn: 1\n---\nX\n", "---\nn: 1\nn: 1.0\n---\nX\n", "its property n would change"),
    ("---\ntags:\n  - a\n---\nX\n", "---\ntags:\n  - a\n  - b\n---\nX\n", "its property tags would change"),
    # what's added leaves their text reading as it did
    ("Text.\n", "Text.\nJoined.\n", "would join its last paragraph: leave a blank line"),
    ("- An item of theirs\n", "- An item of theirs\njoined to it\n", "would join its last paragraph"),
    ("Text.\n", "Text.\n#tag\n", "would join its last paragraph"),
    ("Text.\n\n> his quote\n", "Text.\n\n> his quote\n> theirs\n", "would join its last paragraph"),  # a quote of theirs goes on
    ("> [!note] His callout\n> his line\n", "> [!note] His callout\n> his line\n> theirs\n", "would join its last paragraph"),
    (YOURS, YOURS.replace("A second thought.\n", "A second thought.\nJoined.\n"), "would join its last paragraph"),
    (YOURS, YOURS + "===\n", 'right under their line "#decisions" would make it a heading'),
    (YOURS, YOURS.replace("A second thought.\n", "A second thought.\n\n```\n"), 'opens a fence or an HTML comment it doesn\'t close'),
    (YOURS, YOURS.replace("A second thought.\n", "A second thought.\n\n<!-- hides the rest\n"), "opens a fence or an HTML comment"),
    (YOURS, YOURS.replace("tags: [decisions]", "tags: [decisions"), "its frontmatter would no longer read as YAML"),
    # not the sections a note ends with: a heading of yours follows, or the heading is code, or a setext heading follows
    ("Text.\n### Source\n- a\n## Mine\nmy line\n", "Text.\n### Source\n- a\n- b\n## Mine\nmy line\n", 'a line would come before "## Mine"'),
    ("Text.\n```\n### Related to\n```\nmore\n", "Text.\n```\n### Related to\n- [[X]]\n```\nmore\n", "a line would come before"),
    ("### Tags\n#x\nMine\n---\nmore\n", "### Tags\n#x\n#y\nMine\n---\nmore\n", 'a line would come before "Mine"'),
    # an unclosed frontmatter closed by an addition: its lines become properties, so they'd go
    ("---\ntitle: Open\n", "---\ntitle: Open\n---\nText.\n", 'their line "---" would change or go'),
])
def test_what_an_agent_may_not_change_in_your_note(before, after, said):
    assert said in (notes.only_adds(before, after) or "")


def test_a_value_is_compared_with_its_type():
    assert len({notes._value(v) for v in (True, 1, 1.0, "1", None)}) == 5


@pytest.mark.parametrize(("text", "marked"), [
    ("Text.\n", "---\nwritten_by: agent\n---\nText.\n"),
    ("", "---\nwritten_by: agent\n---\n"),
    ("---\ntitle: A\n---\nText.\n", "---\ntitle: A\nwritten_by: agent\n---\nText.\n"),
    ("---\r\ntitle: A\r\n---\r\nText.\r\n", "---\r\ntitle: A\r\nwritten_by: agent\r\n---\r\nText.\r\n"),
    ("\ufeff---\ntitle: A\n---\n", "\ufeff---\ntitle: A\nwritten_by: agent\n---\n"),
    ("---\n---\nText.\n", "---\nwritten_by: agent\n---\nText.\n"),
    ("---\ntags:\n  - a\n---\n", "---\ntags:\n  - a\nwritten_by: agent\n---\n"),
    ("---\nwritten_by: agent\n---\nText.\n", "---\nwritten_by: agent\n---\nText.\n"),
])
def test_loam_marks_an_agents_new_note_in_its_properties(text, marked):
    assert notes.with_mark(text) == marked


@pytest.mark.parametrize("text", ["---\nwritten_by: me\n---\n", "---\ntitle: [unread\n---\n", "---\n{title: A}\n---\n"])
def test_a_new_note_loam_cant_mark_is_refused_in_words(text):
    with pytest.raises(ApiError) as refused:
        notes.with_mark(text)
    assert (refused.value.status, refused.value.code) == (422, "written_by") and "Nothing was written" in refused.value.message


# --- in a notes base kept in loam -------------------------------------------------------------------------------------------


@pytest.fixture
def kept(owner):
    """A notes base kept in loam with a wiki folder agents file into, and your notes in it."""
    made = add(owner, {"local": True, "lint_paths": ["Wiki/"]})
    assert made.status_code == 201, made.text
    iid = made.json()["id"]
    for path, text in {RESULTING: YOURS, DAILY: "# Monday\nRead about resulting.\n", "Empty.md": ""}.items():
        assert put(owner, iid, path, text).status_code == 201, path
    return iid


def get(client, iid, path, prefix=API) -> dict:
    got = client.get(f"{prefix}/vaults/{iid}/notes/{path}")
    assert got.status_code == 200, got.text
    return got.json()


def committed(settings, iid, path) -> str:
    return git(folder_of(settings, iid), "show", f"HEAD:{path}")


def test_an_agents_change_to_your_note_is_refused_and_an_addition_lands_as_added_lines(owner, settings, conn, kept, make):
    curator = make("curator", {kept: "write"})
    folder, etag = folder_of(settings, kept), get(curator, kept, RESULTING)["etag"]
    at = head(folder)
    for refused in (
        curator.put(f"{API}/vaults/{kept}/notes/{RESULTING}", json={"body": YOURS.replace("Judging a decision", "Judging a call"), "etag": etag}),
        edit(curator, kept, RESULTING, etag, ("A second thought.", "A sharper thought.")),
        edit(curator, kept, RESULTING, etag, ("A second thought.\n", "Inserted.\nA second thought.\n")),
        edit(curator, kept, RESULTING, etag, ("tags: [decisions]", "tags: [decisions, poker]")),
    ):
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "add_only", refused.text
        message = refused.json()["error"]["message"]
        assert message.startswith("This note is your owner's, so you only add to it") and "Nothing was written" in message
    assert head(folder) == at and committed(settings, kept, RESULTING) == YOURS
    added = edit(curator, kept, RESULTING, etag, ("- [[Decision log]]\n", "- [[Decision log]]\n- [[Base rates]]\n"),
                 ("updated: 2026-10-20", "updated: 2026-12-18"), ("summary:", "summary: Judging a call by how it turned out"))
    assert added.status_code == 200, added.text
    assert curator.patch(f"{API}/vaults/{kept}/notes/{RESULTING}", json={"append": "A line at its end."}).status_code == 200
    joined = curator.patch(f"{API}/vaults/{kept}/notes/{DAILY}", json={"append": "See [[Resulting]]."})
    assert joined.json()["error"]["code"] == "add_only" and "leave a blank line" in joined.json()["error"]["message"]
    assert curator.put(f"{API}/vaults/{kept}/notes/{DAILY}", json={"body": "# Monday\nRead about resulting.\n\nSee [[Resulting]].\n",
                                                                   "etag": get(curator, kept, DAILY)["etag"]}).status_code == 200
    diff = git(folder, "diff", f"{at}..HEAD", "--", RESULTING, DAILY).splitlines()
    removed = [line for line in diff if line.startswith("-") and not line.startswith("---")]
    assert removed == ["-summary:", "-updated: 2026-10-20"], diff  # your words are all there: only properties loam lets change
    assert "+- [[Base rates]]" in diff and "+A line at its end." in diff and "+See [[Resulting]]." in diff
    assert not notes.by_agent(get(owner, kept, RESULTING, UI)["frontmatter"])  # still yours
    log = conn.execute("SELECT action, blob_before, blob FROM note_log WHERE path = ? ORDER BY id", (RESULTING,)).fetchall()
    assert [r[0] for r in log] == ["update", "append"] and log[0][1] == etag and log[1][1] == log[0][2]  # each over the one before


def test_a_note_that_isnt_utf8_is_checked_by_its_bytes_and_refused_in_words(app, owner, settings, kept, make):
    folder = folder_of(settings, kept)
    (folder / "Latin.md").write_bytes(b"Caf\xe9 au lait.\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "A note in Latin-1")
    sync(app, kept)
    curator = make("curator", {kept: "write"})
    etag = get(curator, kept, "Latin.md")["etag"]
    refused = curator.put(f"{API}/vaults/{kept}/notes/Latin.md", json={"body": "Caf\u00e9 au lait.\n", "etag": etag})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "add_only", refused.text
    assert 'their line "Caf\ufffd au lait." would change or go' in refused.json()["error"]["message"]
    assert curator.patch(f"{API}/vaults/{kept}/notes/Latin.md", json={"append": "\nAdded."}).status_code == 200
    assert (folder / "Latin.md").read_bytes() == b"Caf\xe9 au lait.\n\nAdded."


def test_an_agents_note_is_marked_and_no_agent_puts_the_mark_on_or_takes_it_off(owner, settings, kept, make):
    curator = make("curator", {kept: "write"})
    made = curator.put(f"{API}/vaults/{kept}/notes/{BASE}", json={"body": "---\ntitle: Base rates\ntype: concept\n---\nHow often it happens.\n"})
    assert made.status_code == 201, made.text
    assert committed(settings, kept, BASE) == "---\ntitle: Base rates\ntype: concept\nwritten_by: agent\n---\nHow often it happens.\n"
    assert get(owner, kept, BASE, UI)["frontmatter"]["written_by"] == "agent"  # the page says so (Knowledge.svelte)
    # its own note: any change, but the mark
    etag = get(curator, kept, BASE)["etag"]
    assert edit(curator, kept, BASE, etag, ("How often it happens.", "How often a thing happens.")).status_code == 200
    etag = get(curator, kept, BASE)["etag"]
    for body in (committed(settings, kept, BASE).replace("written_by: agent\n", ""), committed(settings, kept, BASE).replace("agent\n", "me\n")):
        took = curator.put(f"{API}/vaults/{kept}/notes/{BASE}", json={"body": body, "etag": etag})
        assert took.status_code == 403 and took.json()["error"]["code"] == "written_by", took.text
    # your notes: not by a property added, nor by an append that makes an empty note's frontmatter
    put_on = edit(curator, kept, RESULTING, get(curator, kept, RESULTING)["etag"], ("updated: 2026-10-20\n", "updated: 2026-10-20\nwritten_by: agent\n"))
    appended = curator.patch(f"{API}/vaults/{kept}/notes/Empty.md", json={"append": "---\nwritten_by: agent\n---\n"})
    assert [r.json()["error"]["code"] for r in (put_on, appended)] == ["written_by", "written_by"]
    assert committed(settings, kept, "Empty.md") == ""
    # nor by creating a note that says another writer
    other = curator.put(f"{API}/vaults/{kept}/notes/Wiki/Concepts/Other.md", json={"body": "---\nwritten_by: owner\n---\nX.\n"})
    assert (other.status_code, other.json()["error"]["code"]) == (422, "written_by")
    # you take it off, and the note is yours: the agent only adds to it then
    assert put(owner, kept, BASE, committed(settings, kept, BASE).replace("written_by: agent\n", ""), get(owner, kept, BASE, UI)["etag"]).status_code == 200
    changed = edit(curator, kept, BASE, get(curator, kept, BASE)["etag"], ("How often a thing happens.", "Rewritten."))
    assert changed.json()["error"]["code"] == "add_only"


def test_the_mark_survives_a_rename_a_backup_and_a_restore(app, owner, settings, conn, kept, make, tmp_path):
    curator = make("curator", {kept: "write"})
    assert curator.put(f"{API}/vaults/{kept}/notes/{BASE}", json={"body": "---\ntitle: Base rates\n---\nHow often.\n"}).status_code == 201
    moved = "Wiki/Models/Base rates.md"
    assert owner.patch(f"{UI}/vaults/{kept}/notes/{BASE}", json={"rename": moved}).status_code == 200
    assert notes.by_agent(get(curator, kept, moved)["frontmatter"])
    took = curator.put(f"{API}/vaults/{kept}/notes/{moved}", json={"body": "---\ntitle: Base rates\n---\nHow often.\n", "etag": get(curator, kept, moved)["etag"]})
    assert took.json()["error"]["code"] == "written_by"
    copy = backups.backup(conn, str(tmp_path / "copy.db"))
    assert put(owner, kept, moved, "---\ntitle: Base rates\n---\nMine now.\n", get(owner, kept, moved, UI)["etag"]).status_code == 200
    cli.restore(conn, str(copy))
    start(settings)
    assert committed(settings, kept, moved) == "---\ntitle: Base rates\nwritten_by: agent\n---\nHow often.\n"


def finish(run, job_id: int, *sources: dict) -> None:
    done = run.post(f"{API}/ingest/{job_id}", json={"sources": [{"vault_id": s["vault_id"], "path": s["path"], "sha": s["sha"], "outcome": "skipped"}
                                                                for s in sources]})
    assert done.status_code == 200, done.text


def waiting(agent) -> list[str]:
    got = agent.get(f"{API}/ingest/inputs", params={"job": "daily"})
    assert got.status_code == 200, got.text
    return [s["path"] for s in got.json()["sources"]]


def test_only_your_writing_is_new_material_and_the_curators_additions_never_bring_a_note_back(app, owner, orchestrator, kept, make):
    curator = make("curator", {kept: "write"})
    job = owner.post(f"{UI}/ingest/jobs", json={"name": "daily", "agent_id": curator.id,
                                                "sources": [{"vault_id": kept, "patterns": ["Daily/**", "Wiki/**"], "target_vault_id": kept}]})
    assert job.status_code == 201, job.text
    assert curator.put(f"{API}/vaults/{kept}/notes/{BASE}", json={"body": "---\ntitle: Base rates\n---\nHow often.\n"}).status_code == 201
    run = run_as(app, owner, orchestrator, curator)
    sources = run.get(f"{API}/ingest/inputs", params={"job": "daily"}).json()["sources"]
    assert sorted(s["path"] for s in sources) == [DAILY, RESULTING]  # an agent's note is never one
    # in the run, the curator adds to a source before it reports the version it read
    assert run.patch(f"{API}/vaults/{kept}/notes/{DAILY}", json={"append": "\nSee [[Base rates]]."}).status_code == 200
    finish(run, job.json()["id"], *sources)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "done"}).status_code in (200, 204)
    assert waiting(curator) == []
    # later, a link added to a note it dealt with
    assert curator.patch(f"{API}/vaults/{kept}/notes/{RESULTING}", json={"append": "- [[Base rates]]"}).status_code == 200
    assert curator.patch(f"{API}/vaults/{kept}/notes/{DAILY}", json={"append": "\n\nAnd [[Resulting]]."}).status_code == 200
    assert waiting(curator) == []
    # a sentence of yours: picked up, once
    now = get(owner, kept, RESULTING, UI)
    assert put(owner, kept, RESULTING, now["body"] + "A sentence of mine.\n", now["etag"]).status_code == 200
    [again] = curator.get(f"{API}/ingest/inputs", params={"job": "daily"}).json()["sources"]
    assert again["path"] == RESULTING and "A sentence of mine." in again["text"]
    later = run_as(app, owner, orchestrator, curator)
    finish(later, job.json()["id"], again)
    assert waiting(curator) == []


def test_the_weekly_lint_asks_of_your_note_only_what_an_agent_can_do(app, owner, kept, make):
    curator = make("curator", {kept: "write"})
    yours = "---\ntitle: Resulting\ntype: concept\ncreated: 2026-09-01\nupdated: 2026-10-20\n---\nJudging by [[Nowhere]].\n"
    assert put(owner, kept, RESULTING, yours, get(owner, kept, RESULTING, UI)["etag"]).status_code == 200
    theirs = yours.replace("Resulting", "Base rates").replace("Nowhere", "Elsewhere")
    assert curator.put(f"{API}/vaults/{kept}/notes/{BASE}", json={"body": theirs}).status_code == 201
    assert owner.post(f"{UI}/lint/jobs", json={"vault_id": kept, "agent_id": curator.id}).status_code == 201
    got = curator.get(f"{API}/vaults/{kept}/lint/inputs")
    assert got.status_code == 200, got.text
    by = {(p["path"], p["rule"]): p for p in got.json()["problems"]}
    assert (RESULTING, "shape") not in by  # not asked for closing sections: only an agent's note is
    assert {p["rule"] for p in by[(BASE, "shape")]["problems"]} == {"related", "tags"}
    assert by[(RESULTING, "broken_link")]["yours"] is True and by[(RESULTING, "broken_link")]["message"].endswith("report it review")
    assert "yours" not in by[(BASE, "broken_link")]
    # the write lint: as the weekly one, by the note at the path (a new one is an agent's)
    asked = {p: {x["rule"] for x in curator.post(f"{API}/vaults/{kept}/lint", json={"path": p, "body": yours}).json()["problems"]}
             for p in (RESULTING, "Wiki/Concepts/New.md")}
    assert not asked[RESULTING] & {"related", "tags"} and {"related", "tags"} <= asked["Wiki/Concepts/New.md"]


def test_a_question_about_your_note_settled_stays_so_through_agents_additions(app, owner, orchestrator, kept, make):
    """A broken link in your text sent to review isn't asked again when the curator adds a backlink to the note, nor when
    it adds one before it reports; a line of yours asks it again."""
    curator = make("curator", {kept: "write"})
    yours = "---\ntitle: Resulting\ntype: concept\ncreated: 2026-09-01\nupdated: 2026-10-20\n---\nJudging by [[Nowhere]].\n"
    assert put(owner, kept, RESULTING, yours, get(owner, kept, RESULTING, UI)["etag"]).status_code == 200
    job = owner.post(f"{UI}/lint/jobs", json={"vault_id": kept, "agent_id": curator.id})
    assert job.status_code == 201, job.text

    def broken() -> list[dict]:
        got = curator.get(f"{API}/vaults/{kept}/lint/inputs")
        assert got.status_code == 200, got.text
        return [p for p in got.json()["problems"] if p["path"] == RESULTING and p["rule"] == "broken_link"]

    [link] = broken()
    run = run_as(app, owner, orchestrator, curator)
    assert run.patch(f"{API}/vaults/{kept}/notes/{RESULTING}", json={"append": "\n### Related to\n- [[Daily/2026-12-01]]"}).status_code == 200
    review = {k: link[k] for k in ("path", "sha", "rule", "key")} | {"outcome": "review", "reason": "a link in the owner's text"}
    assert run.post(f"{API}/lint/{job.json()['id']}", json={"problems": [review]}).status_code == 200
    assert broken() == []
    assert curator.patch(f"{API}/vaults/{kept}/notes/{RESULTING}", json={"append": "- [[Empty]]"}).status_code == 200
    assert broken() == []
    now = get(owner, kept, RESULTING, UI)
    assert put(owner, kept, RESULTING, now["body"].replace("Judging by", "Judging, by"), now["etag"]).status_code == 200
    assert [p["key"] for p in broken()] == ["Nowhere"]


def test_the_lint_rules_skip_closing_sections_and_mark_your_broken_links():
    text = "---\ntitle: A\ntype: concept\ncreated: 2026-09-01\nupdated: 2026-10-20\n---\nSee [[Nowhere]].\n"
    assert {p["rule"] for p in lint.problems("Wiki/Concepts/A.md", text, {}, ["Wiki/"])} >= {"related", "tags"}
    assert lint.problems("Wiki/Concepts/A.md", text, {}, ["Wiki/"], closing=False) == []
    index = {"Wiki/Concepts/A.md": notes._entry("Wiki/Concepts/A.md", "A", {"type": "concept"}, "2026-11-01", "a" * 40, False, False)
             | {"_links": ["Nowhere"], "_embeds": [], "_across": []}}
    for yours in (frozenset(), frozenset(index)):
        found = vault_lint.check(index, {"Wiki/Concepts/A.md": text}.get, ["Wiki/"], date(2026, 11, 10), yours=yours)
        [link] = [p for p in found if p["rule"] == "broken_link"]
        assert link.get("yours", False) == bool(yours) and ("report it review" in link["message"]) == bool(yours)
        assert [p["rule"] for p in found if p["rule"] == "shape"] == ([] if yours else ["shape"])


def test_a_git_vault_keeps_its_rules(app, owner, monkeypatch, make):
    remote = VaultRemote(monkeypatch)
    gv = connect(owner, remote, name="Personal", lint_paths=["📘 Knowledge/"])
    curator = make("curator", {gv: "write"})
    path = "📘 Knowledge/Concepts/Resulting.md"
    seen = curator.get(f"{API}/vaults/{gv}/notes/{path}").json()["etag"]
    assert edit(curator, gv, path, seen, ("Judging a decision by its outcome.", "Judging a call by its outcome.")).status_code == 200
    assert curator.put(f"{API}/vaults/{gv}/notes/📘 Knowledge/Concepts/New.md", json={"body": "---\ntitle: New\n---\nX.\n"}).status_code == 201
    assert remote.read("📘 Knowledge/Concepts/New.md") == "---\ntitle: New\n---\nX.\n"  # no mark
    remote.write("Daily/2026-12-01.md", "---\nwritten_by: agent\n---\nA day.\n")
    sync(app, gv)
    job = owner.post(f"{UI}/ingest/jobs", json={"name": "daily", "agent_id": curator.id,
                                                "sources": [{"vault_id": gv, "patterns": ["Daily/**"], "target_vault_id": gv}]})
    assert job.status_code == 201, job.text
    assert waiting(curator) == ["Daily/2026-12-01.md"]  # a source, as before
