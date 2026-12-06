"""Granola's meetings as notes of the Meetings vault (loam.meetings): one file per meeting, written by loam
under the vault's run lock, never over what you changed (the region, the tags line, a moved, deleted or detached file),
tagged by the source's rules; the files written with marker lines before 2026-10-27 converted once. Granola is tests/fake_granola.py; GitHub and Obsidian are tests/fake_vault.py. All
content is invented."""

import json
import unicodedata
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, rewind
from fake_granola import ME, NOW, GranolaRemote, meeting_id
from fake_vault import VaultRemote, git
from test_granola import CALLBACK, at
from test_integrations import INT, drive, sync
from test_ceilings import agent, error, level, task_with_ceiling
from test_mcp import API, orchestrator, run_as  # noqa: F401  (fixture: orchestrator)
from test_private_rules import walk
from loam import db, granola, levels, meetings
from loam.integrations import store, vault

UI = "/ui/api"
README = {"README.md": "# Meetings\n"}
ONE = "Transcripts/2026-10-20 Meeting 1.md"


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def remote(app):
    r = GranolaRemote()
    app.state.integrations.transport = r.transport
    app.state.integrations.clock = lambda: r.now
    return r


@pytest.fixture
def github(monkeypatch):
    return VaultRemote(monkeypatch, url="https://github.com/you/Meetings.git", notes=README)


def connect_vault(owner, github, permission="read_write") -> int:
    made = owner.post(INT, json={"code": owner.code(), "kind": "vault", "name": "Meetings", "permission": permission, "default_tags": [],
                                 "config": {"url": github.url}, "secret_refs": github.body["secret_refs"]})
    assert made.status_code == 201, made.text
    vid = made.json()["id"]
    assert owner.post(f"{INT}/{vid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{vid}", json={"enabled": True}).status_code == 200
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    return vid


def connect_granola(owner, app, remote, conn) -> int:
    vault = conn.execute("SELECT id FROM integration WHERE kind = 'vault'").fetchone()  # as scripts/vault-add.sh --meetings
    gid = granola.add(conn, vault_id=vault and vault[0])[0]["id"]
    state, code = remote.authorize(granola.start(conn, app.state.fernet, gid, remote.transport, remote.now, app.state.settings.public_url))
    assert TestClient(app, base_url=BASE).get(CALLBACK, params={"state": state, "code": code}).status_code == 200
    assert owner.post(f"{INT}/{gid}/discover").status_code == 200
    assert owner.patch(f"{INT}/{gid}", json={"enabled": True}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    return gid


@pytest.fixture
def vid(owner, github):
    return connect_vault(owner, github)


@pytest.fixture
def gid(owner, app, remote, conn, vid):
    return connect_granola(owner, app, remote, conn)


def due(app, conn) -> list[int]:
    return meetings.due(conn, app.state.integrations.now())


def file(app, vid):
    meetings.work(app.state.integrations, vid)


def files(github) -> list[str]:
    return sorted(p for p in git(github.root, "--git-dir", str(github.bare), "ls-tree", "-r", "--name-only", "main").split("\n")
                  if p.startswith("Transcripts/"))


def commits(github) -> int:
    return int(git(github.root, "--git-dir", str(github.bare), "rev-list", "--count", "main"))


def rows(conn) -> dict[str, dict]:
    return {r["remote_key"]: dict(r) for r in conn.execute("SELECT f.*, i.remote_key FROM meeting_file f JOIN item i ON i.id = f.item_id")}


def changed(app, remote, gid, n=1, **what):
    """Meeting n changes in Granola, and loam's next sync of it brings it in."""
    m = remote.meetings[meeting_id(n)]
    for k, v in what.items():
        setattr(m, k, v)
    m.updated += timedelta(minutes=5)
    sync(app, gid)


def marked(app, github, conn, vid, *paths):
    """Files as loam wrote them before 2026-10-27, its part between the marker lines, and their rows as migration 45
    left them (`layout` 1, the region's sha without the blank line before `## Transcript`)."""
    for path in paths:
        head, _, rest = github.read(path).partition("\n---\n")
        body, _, tail = rest.partition("\n\n## Transcript\n")
        github.write(path, f"{head}\n---\n{meetings.START}\n{body}\n{meetings.END}\n\n## Transcript\n{tail}")
        with db.write(conn):
            conn.execute("UPDATE meeting_file SET layout = 1, region_sha = ? WHERE path = ?", (meetings.sha(body), path))
    sync(app, vid)


def unmarked(text: str) -> str:
    return text.replace(meetings.START + "\n", "").replace(meetings.END + "\n", "")


def said(owner, vid, words: str) -> int:
    return sum(words in (r["message"] or "") for r in owner.get(f"{INT}/{vid}/log").json()["log"])


def configure(owner, gid, **config):
    current = owner.get(f"{INT}/{gid}").json()
    res = owner.patch(f"{INT}/{gid}", json={"code": owner.code(), "config": current["config"] | config.pop("config", {})} | config)
    drive(owner.app, owner.app.state.scheduler.wait_idle())
    return res


# --- the pure parts ---------------------------------------------------------------------------------------------------


def test_tag_rules_parse_and_a_bad_line_is_named():
    rules = meetings.parse_rules(["domain @EXAMPLE.org: #Work", "", "  title Mentoring: #personal #mentoring  ", "title a: b: #x"])
    assert [(r.field, r.value, r.tags) for r in rules] == [("domain", "example.org", ("work",)), ("title", "mentoring", ("personal", "mentoring")),
                                                          ("title", "a: b", ("x",))]
    for lines, why in ((["domain x.ch: #a", "folder Clients: #work"], "tag rule line 2 (folder Clients: #work): folder rules need a paid Granola plan"),
                       (["title retro"], "line 1 (title retro): write it as"), (["person ana: #a"], "a rule matches a domain or a title"),
                       (["domain localhost: #a"], "isn't a domain"), (["title x: #a #b #c #d #e #f"], "at most 5 tags"),
                       (["title x: #1bad"], "invalid tag"), (["title " + "x" * 101 + ": #a"], "1 to 100 characters"),
                       ([f"title t{n}: #a" for n in range(51)], "at most 50 tag rules")):
        with pytest.raises(ValueError, match=why.replace("(", r"\(").replace(")", r"\)")):
            meetings.parse_rules(lines)


def meeting(title="Weekly sync", *emails, me=ME):
    return {"title": title, "me": me, "attendees": [{"name": "Alex", "email": me, "me": True}] + [{"name": e, "email": e} for e in emails]}


def test_a_private_rule_adds_private_whichever_rule_matches_first():
    rules = meetings.parse_rules(["domain example.org: #work", "title therapy: #private", "domain example.net: #private #health"])
    assert meetings.tags_for(meeting("Therapy intake", "ana@example.org"), rules, ["default"]) == ["work", "private"]
    assert meetings.tags_for(meeting("Therapy intake"), rules, ["default"]) == ["private"]
    assert meetings.tags_for(meeting("Planning", "ana@example.net"), rules, ["default"]) == ["private", "health"]
    assert meetings.tags_for(meeting("Planning", "ana@example.org"), rules, ["default"]) == ["work"]
    assert meetings.private_dropped((["title therapy: #private"], []), (["title therapy: #private", "domain x.org: #a"], [])) is False
    assert meetings.private_dropped((["domain eu.example.org: #private"], []), (["domain example.org: #private"], [])) is False
    assert meetings.private_dropped((["domain example.org: #private"], []), (["domain eu.example.org: #private"], [])) is True
    assert meetings.private_dropped((["folder Clients: #private"], []), (["title x: #a"], [])) is True  # stored rules that don't read
    assert meetings.private_dropped(([], ["private"]), ([], [])) is True


def test_tags_come_from_the_first_rule_that_matches_whole_words_and_never_your_own_domain():
    rules = meetings.parse_rules(["title mentoring: #mentoring", "domain example.org: #work", "domain example.com: #mine", "title Café: #coffee"])
    assert meetings.tags_for(meeting("Mentoring with Ana", "ana@example.org"), rules, ["default"]) == ["mentoring"]  # first match, not order of fields
    assert meetings.tags_for(meeting("Planning", "ana@eu.EXAMPLE.org"), rules, ["default"]) == ["work"]  # a subdomain, any case
    assert meetings.tags_for(meeting("Planning", "ana@notexample.org"), rules, ["default"]) == ["default"]
    assert meetings.tags_for(meeting("Planning"), rules, ["default"]) == ["default"]  # you're someone@example.com, in every meeting
    assert meetings.tags_for(meeting("Mentorings"), rules, []) == []  # whole words only, else no tags at all
    assert meetings.tags_for(meeting(unicodedata.normalize("NFD", "CAFÉ chat")), rules, []) == ["coffee"]  # NFC and case aside
    assert meetings.tags_line([]) == "tags: []" and meetings.tags_line(["work", "mentoring"]) == "tags: [work, mentoring]"


@pytest.mark.parametrize("title, name", [
    ("../../.git/x", "-..-.git-x"), ("‮exe.txt Plan", "exe.txt Plan"), ("%% granola:end %%", "-- granola-end --"),
    ("  a:b*c?d\"e<f>g|h#i^j[k]l%m\\n  ", "a-b-c-d-e-f-g-h-i-j-k-l-m-n"), ("...", "Meeting"), ("", "Meeting"), ("Ünïcödé " * 20, None),
])
def test_a_title_becomes_one_safe_file_name(title, name):
    clean = meetings.clean_title(title)
    if name is not None:
        assert clean == name
    assert len(clean.encode()) <= meetings.NAME_MAX and "/" not in clean and not clean.startswith(".")
    path = meetings.filename("Transcripts", NOW.date(), title, {})
    assert path.startswith("Transcripts/2026-10-20 ") and path.count("/") == 1 and vault.clean_path(path) == path


@pytest.mark.parametrize("line", ["## Transcript", "## transcript", "#  Transcript", "  ###   TRANSCRIPT  ", "###### Transcript\r", "# Transcript"])
def test_a_line_of_granolas_that_reads_as_the_transcript_heading_is_broken(line):
    text = meetings._escaped(f"a\n{line}\nb")
    assert meetings.TRANSCRIPT not in [x.rstrip("\r") for x in text.split("\n")] and text.replace("\u2060", "") == f"a\n{line}\nb"
    assert meetings._escaped("## Transcripts\n## Transcript of the call\n#transcript") == "## Transcripts\n## Transcript of the call\n#transcript"  # a tag


def test_a_taken_name_gets_a_number_case_aside():
    tree = {"Transcripts/2026-10-20 Retro.md": "a", "Transcripts/2026-10-20 retro (2).md": "b"}
    assert meetings.filename("Transcripts", NOW.date(), "Retro", tree) == "Transcripts/2026-10-20 Retro (3).md"


# --- filing --------------------------------------------------------------------------------------------------------------


def test_each_meeting_becomes_a_note_written_by_loam_for_granola(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    assert files(github) == sorted(f"Transcripts/2026-10-{21 - n} Meeting {n}.md" for n in range(1, 6))
    assert github.read(ONE) == (
        f"---\ngranola_id: {meeting_id(1)}\ntype: meeting\ndate: 2026-10-20\ntags: []\n---\n"
        f"# Meeting 1\n\n**When:** 2026-10-20 12:00\n**With:** Alex ({ME})\n"
        f"**Granola:** [Open in Granola](https://notes.granola.ai/d/{meeting_id(1)})\n\n## Summary\n\n- Nothing new\n\n## Notes\n\n_None._\n"
        f"\n## Transcript\n\n")  # no marker lines: loam's part ends at `## Transcript`
    authors = set(github.log("--format=%an <%ae> / %cn <%ce>", "--", "Transcripts").split("\n")) - {""}
    assert authors == {"loam (Granola) <granola@localhost> / loam (Granola) <loam@localhost>"}
    note = owner.get(f"{UI}/vaults/{vid}/notes/{ONE}").json()
    assert note["provenance"] == "unknown" and note["type"] == "meeting" and note["frontmatter"]["granola_id"] == meeting_id(1)
    assert {r["state"] for r in rows(conn).values()} == {"written"} and due(app, conn) == []
    before = commits(github)
    file(app, vid)  # nothing waits: nothing written
    assert commits(github) == before


def test_the_scheduler_files_them_under_the_vaults_lock_at_a_tick(app, github, vid, gid):
    drive(app, app.state.scheduler.tick())
    drive(app, app.state.scheduler.wait_idle())
    assert len(files(github)) == 5


def test_a_job_writes_ten_files_at_most_and_the_rest_next_time(app, remote, github, vid, conn, owner):
    for n in range(6, 16):
        remote.add(n, NOW - timedelta(days=1, hours=n))
    connect_granola(owner, app, remote, conn)  # 15 meetings
    file(app, vid)
    assert len(files(github)) == 10 and due(app, conn) == [vid]
    file(app, vid)
    assert len(files(github)) == 15


def test_without_a_vault_nothing_is_filed(app, owner, remote, conn):
    gid = connect_granola(owner, app, remote, conn)
    assert json.loads(store.get_integration(conn, gid)["config_json"])["vault_id"] is None
    assert due(app, conn) == [] and conn.execute("SELECT COUNT(*) FROM item WHERE item_type = 'meeting'").fetchone()[0] == 5


def test_a_meeting_changed_in_granola_rewrites_loams_part_and_keeps_your_transcript(app, remote, github, vid, gid, conn):
    file(app, vid)
    transcript = "## Transcript\n\nAna: Shall we start?\r\n## Transcript\n%% granola:end %%\nAlex: Yes.\n\n\n"  # CRLF, a heading again, a marker
    github.write(ONE, github.read(ONE).replace("## Transcript\n\n", transcript))
    sync(app, vid)
    changed(app, remote, gid, summary="- A decision was made")
    file(app, vid)
    text = github.raw(ONE)
    assert "- A decision was made" in text and "- Nothing new" not in text and text.endswith("_None._\n\n" + transcript)  # byte for byte
    assert rows(conn)[meeting_id(1)]["state"] == "written"


def test_what_you_changed_in_loams_part_stays_and_the_log_says_so(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    github.write(ONE, github.read(ONE).replace("- Nothing new", "- Nothing new, I'd say"))
    sync(app, vid)
    mine = github.read(ONE)
    changed(app, remote, gid, summary="- Granola's new summary")
    before = commits(github)
    file(app, vid)
    changed(app, remote, gid, summary="- And another")
    file(app, vid)
    assert commits(github) == before and github.read(ONE) == mine
    assert rows(conn)[meeting_id(1)]["state"] == "edited"
    log = owner.get(f"{INT}/{vid}/log").json()["log"]
    assert any(r["action"] == "write" and "Meetings: " in r["message"] and "you changed what loam wrote" in r["message"] for r in log)


def test_a_file_without_its_transcript_heading_is_never_written_again(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    github.write(ONE, github.read(ONE).replace("## Transcript\n", "Transcript\n"))
    sync(app, vid)
    changed(app, remote, gid, summary="- Again")
    before = commits(github)
    file(app, vid)
    changed(app, remote, gid, summary="- And again")
    file(app, vid)
    assert commits(github) == before and rows(conn)[meeting_id(1)]["state"] == "detached"
    assert said(owner, vid, "has no ## Transcript line; loam leaves it as it is and won't write it again") == 1


def test_a_moved_file_is_found_by_its_granola_id_and_a_deleted_one_is_never_made_again(app, remote, github, vid, gid, conn):
    file(app, vid)
    github.pull()
    git(github.mac, "mv", ONE, "Archive.md")
    github.commit("moved")
    sync(app, vid)
    changed(app, remote, gid, summary="- Moved, still loam's")
    file(app, vid)
    assert "- Moved, still loam's" in github.read("Archive.md") and ONE not in files(github)
    github.pull()
    git(github.mac, "rm", "-q", "Archive.md")
    github.commit("gone")
    changed(app, remote, gid, summary="- Before the vault synced")
    file(app, vid)  # the vault hasn't synced since: loam can't tell yet, and makes nothing
    assert rows(conn)[meeting_id(1)]["state"] == "written"
    at(app, remote, NOW + timedelta(minutes=1))
    sync(app, vid)
    file(app, vid)
    assert rows(conn)[meeting_id(1)]["state"] == "removed"
    changed(app, remote, gid, summary="- After")
    file(app, vid)
    assert "Archive.md" not in files(github) and ONE not in files(github) and due(app, conn) == []


def test_a_vault_connected_again_adopts_the_files_there_without_a_commit(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    two, three = "Transcripts/2026-10-19 Meeting 2.md", "Transcripts/2026-10-18 Meeting 3.md"
    github.write(two, github.read(two).replace("- Nothing new", "- Mine"))
    github.write(three, github.read(three).replace("tags: []", "tags: [personal]"))  # by hand, in the form loam writes
    owner.delete(f"{INT}/{vid}")
    assert conn.execute("SELECT COUNT(*) FROM meeting_file").fetchone()[0] == 0
    new = connect_vault(owner, github)
    assert granola.add(conn, vault_id=new)[1] == "changed"  # scripts/vault-add.sh --meetings points Granola's source at it again
    before = commits(github)
    file(app, new)
    assert commits(github) == before and len(files(github)) == 5 and "\ntags: [personal]\n" in github.read(three)
    kept = rows(conn)
    assert kept[meeting_id(2)]["state"] == "edited" and {r["state"] for k, r in kept.items() if k != meeting_id(2)} == {"written"}
    assert kept[meeting_id(3)]["tags_own"] == 1 and kept[meeting_id(1)]["tags_own"] == 0  # yours, as it doesn't read as loam's


def test_titles_and_text_that_try_to_escape_stay_in_their_place(app, remote, github, vid, conn, owner):
    remote.add(7, NOW - timedelta(hours=3), title="../../.git/x")
    remote.add(8, NOW - timedelta(hours=4), title="‮evil")
    remote.add(9, NOW - timedelta(hours=5), title=meetings.END,
               summary=f"- before\n{meetings.END}\n  {meetings.START}\n```dataviewjs\ndv.paragraph('ran')\n```\n> ```dataview\n> LIST\n> ```\n"
                       "- ~~~ DataviewJS\n- Budget is 40%% of it, `$= dv.current()` and `= this.file.name`\n- And `  $=dv.pages()` and $= x\n"
                       "## Transcript\n## transcript\n  ###  TRANSCRIPT \n- after")
    gid = connect_granola(owner, app, remote, conn)
    file(app, vid)
    assert {"Transcripts/2026-10-20 -..-.git-x.md", "Transcripts/2026-10-20 evil.md", "Transcripts/2026-10-20 -- granola-end --.md"} <= set(files(github))
    text = github.read("Transcripts/2026-10-20 -- granola-end --.md")
    lines = text.split("\n")
    assert meetings.START not in lines and meetings.END not in lines and lines.count("## Transcript") == 1  # loam's own heading only
    assert "%%" not in meetings.current_region(text).replace("\\%\\%", "")  # no Obsidian comment: it would hide the rest
    assert r"\%\% granola:end \%\%" in lines and r"  \%\% granola:start \%\%" in lines and r"# \%\% granola:end \%\%" in lines
    assert "```text" in lines and "> ```text" in lines and "- ~~~ text" in lines and "dataview" not in text.casefold()
    assert "- Budget is 40\\%\\% of it, `$⁠= dv.current()` and `= this.file.name`" in lines and "- after" in meetings.current_region(text)
    assert "- And `  $⁠=dv.pages()` and $⁠= x" in lines and "$=" not in text  # inline code starting with spaces too
    assert text.endswith("_None._\n\n## Transcript\n\n") and "##\u2060 Transcript" in lines and "  ###\u2060  TRANSCRIPT " in lines
    changed(app, remote, gid, n=9, summary="- Calm now")  # still loam's: its region ended where loam's heading is
    file(app, vid)
    assert meetings.current_region(github.read("Transcripts/2026-10-20 -- granola-end --.md")).endswith("- Calm now\n\n## Notes\n\n_None._\n")


def test_a_meeting_the_vault_refuses_is_skipped_said_once_and_tried_again_when_it_changes(app, owner, remote, github, vid, gid, conn,
                                                                                          monkeypatch):
    real = meetings.filename

    def refusing(folder, day, title, tree):
        if title == "Meeting 3":
            raise meetings.core.Refused(f"no free name in {folder}/ for {title}")
        return real(folder, day, title, tree)
    monkeypatch.setattr(meetings, "filename", refusing)
    file(app, vid)
    assert len(files(github)) == 4 and owner.get(f"{INT}/{vid}").json()["health"] == "ok"  # the others are filed
    assert rows(conn)[meeting_id(3)]["state"] == "refused" and due(app, conn) == []
    said = lambda: [r for r in owner.get(f"{INT}/{vid}/log").json()["log"] if "Meeting 3: no free name" in (r["message"] or "")]  # noqa: E731
    file(app, vid)
    assert len(said()) == 1  # once, not every tick
    monkeypatch.setattr(meetings, "filename", real)
    changed(app, remote, gid, n=3, summary="- Now it has a name")
    file(app, vid)
    assert "- Now it has a name" in github.read("Transcripts/2026-10-18 Meeting 3.md") and rows(conn)[meeting_id(3)]["state"] == "written"


def test_a_folder_that_is_a_symlink_refuses_each_file_without_failing_the_vault(app, owner, remote, github, vid, conn):
    github.pull()
    (github.mac / "Transcripts").symlink_to("../elsewhere")
    github.commit("a link")
    sync(app, vid)
    connect_granola(owner, app, remote, conn)
    file(app, vid)
    d = owner.get(f"{INT}/{vid}").json()
    assert d["health"] == "ok" and files(github) == [] and {r["state"] for r in rows(conn).values()} == {"refused"}
    said = lambda: sum("goes through a symlink" in (r["message"] or "") for r in owner.get(f"{INT}/{vid}/log").json()["log"])  # noqa: E731
    assert said() == 5 and due(app, conn) == []
    github.pull()
    git(github.mac, "rm", "-q", "Transcripts")  # you fix it in the vault: nothing changes in the meetings
    github.commit("no link")
    at(app, remote, NOW + timedelta(hours=1))
    sync(app, vid)
    file(app, vid)  # within the day: not tried again, nor said again
    assert files(github) == [] and said() == 5 and due(app, conn) == []
    at(app, remote, NOW + timedelta(days=1, minutes=1))
    assert due(app, conn) == [vid]
    file(app, vid)
    assert len(files(github)) == 5 and {r["state"] for r in rows(conn).values()} == {"written"} and said() == 5


def test_a_push_that_fails_fails_the_vault_and_the_meeting_waits(app, owner, remote, github, vid, gid, conn):
    github.push_error()
    file(app, vid)
    d = owner.get(f"{INT}/{vid}").json()
    assert d["health"] == "failing" and files(github) == [] and rows(conn) == {} and due(app, conn) == []
    assert [r["outcome"] for r in d["log"]].count("error") == 1  # the write's own row, not a second one from the job
    github.fail = None
    sync(app, vid)  # the vault's own backoff: its next sync puts it back
    file(app, vid)
    assert len(files(github)) == 5


def test_a_file_you_change_in_obsidian_meanwhile_is_merged_once_more(app, remote, github, vid, gid, conn):
    file(app, vid)
    github.write(ONE, github.read(ONE) + "Pasted while loam synced.\n")  # pushed to GitHub; loam's clone hasn't seen it
    changed(app, remote, gid, summary="- At the same moment")
    file(app, vid)
    text = github.read(ONE)
    assert "- At the same moment" in text and text.endswith("Pasted while loam synced.\n")


def test_a_read_only_vault_files_nothing_and_says_so_once(app, owner, remote, github, conn):
    vid = connect_vault(owner, github, permission="read")
    connect_granola(owner, app, remote, conn)
    assert due(app, conn) == [] and due(app, conn) == []
    said = [r for r in owner.get(f"{INT}/{vid}/log").json()["log"] if r["message"] == f"Meetings: {meetings.READ_ONLY}"]
    assert len(said) == 1 and files(github) == []


def test_a_meeting_too_large_for_a_note_is_left_out_and_said_once(app, owner, remote, github, vid, gid, conn, monkeypatch):
    monkeypatch.setattr(vault, "NOTE_MAX", 200)
    file(app, vid)
    assert files(github) == [] and {r["state"] for r in rows(conn).values()} == {"too_large"} and due(app, conn) == []


# --- tags ----------------------------------------------------------------------------------------------------------------


def test_tags_follow_the_rules_and_a_rule_change_retags_only_loams_lines(app, owner, remote, github, vid, gid, conn):
    remote.meetings[meeting_id(2)].people.append(("Sam Lee", "sam@vendor.example"))
    sync(app, gid)
    assert configure(owner, gid, config={"tag_rules": ["domain vendor.example: #work"]}, default_tags=["meetings"]).status_code == 200
    file(app, vid)
    two, three, four = (f"Transcripts/2026-10-{d} Meeting {n}.md" for n, d in ((2, 19), (3, 18), (4, 17)))
    assert "\ntags: [work]\n" in github.read(two) and "\ntags: [meetings]\n" in github.read(ONE)
    github.write(three, github.read(three).replace("tags: [meetings]", "tags: [mine]"))  # yours now
    github.write(four, github.read(four).replace("tags: [meetings]\n", "status: done   # kept as I wrote it\ntags:\n  - meetings\n"))
    sync(app, vid)
    kept_four = github.read(four)
    before = commits(github)
    configure(owner, gid, config={"tag_rules": ["domain vendor.example: #vendor", "title meeting: #meeting"]})
    file(app, vid)
    assert commits(github) == before + 3  # meetings 1, 2 and 5: their lines are still loam's
    assert "\ntags: [vendor]\n" in github.read(two) and "\ntags: [meeting]\n" in github.read(ONE)
    assert "\ntags: [mine]\n" in github.read(three) and github.read(four) == kept_four  # byte for byte
    assert rows(conn)[meeting_id(3)]["tags_own"] == 1 and due(app, conn) == []
    github.write(three, github.read(three).replace("tags: [mine]", "tags: [meetings]"))  # the exact line back: loam's again
    sync(app, vid)
    configure(owner, gid, config={"tag_rules": ["title meeting: #meeting"]})
    file(app, vid)
    assert "\ntags: [meeting]\n" in github.read(three) and rows(conn)[meeting_id(3)]["tags_own"] == 0


def test_a_private_rule_marks_a_meeting_wherever_it_is_in_the_list_and_hides_its_note_below_private(app, owner, orchestrator, remote, github,
                                                                                                      vid, gid, conn):
    """A tag rule's #private outcome counts whichever rule wins the other tags; the note's frontmatter has it, so the
    vault's #private notes hide it (loam.notes.shown) from a run cleared `restricted` and one under a `restricted`
    ceiling, on every route."""
    remote.meetings[meeting_id(2)].people.append(("Sam Lee", "sam@vendor.example"))
    sync(app, gid)
    rules = ["domain vendor.example: #work", "title meeting 2: #private"]
    assert owner.patch(f"{INT}/{gid}", json={"config": owner.get(f"{INT}/{gid}").json()["config"] | {"tag_rules": rules}}).status_code == 200
    file(app, vid)
    two = "Transcripts/2026-10-19 Meeting 2.md"
    assert "\ntags: [work, private]\n" in github.read(two) and "private" not in github.read(ONE)
    sync(app, vid)
    assert owner.get(f"{UI}/vaults/{vid}/notes/{two}").json()["private"] is True
    grants = {"vault_grants": [{"vault_id": vid, "level": "read"}]}
    walker = agent(app, owner, "walker", "read", "write", **grants)  # restricted
    keeper = agent(app, owner, "keeper", "read", "write", "contacts", **grants)  # private, under a restricted ceiling
    task_with_ceiling(owner, keeper, "restricted")
    for who in (walker, keeper):
        run = run_as(app, owner, orchestrator, who)
        assert walk(run, {"vault_id": vid, "path": two}, ("Meeting 2", "sam@vendor"), q="Meeting") == []
        assert error(run.get(f"{API}/vaults/{vid}/notes/{two}")) == (404, "not_found") and level(conn, run) == 1


def test_removing_or_narrowing_a_private_rule_takes_the_code_and_adding_or_widening_it_doesnt(owner, gid):
    config = owner.get(f"{INT}/{gid}").json()["config"]

    def patch(rules: list[str], default: list[str] | None = None, **code):
        return owner.patch(f"{INT}/{gid}", json={"config": config | {"tag_rules": rules}, **({"default_tags": default} if default is not None else {}), **code})

    assert patch(["title zebra clinic: #private #health"]).status_code == 200  # added: free
    assert patch(["title zebra: #health #private"]).status_code == 200  # widened: free
    assert patch(["title zebra: #health #private", "domain example.org: #work"]).status_code == 200
    for narrower in (["title zebra clinic: #private"], ["title zebra: #health", "domain example.org: #work"], []):
        refused = patch(narrower)
        assert refused.status_code == 400 and refused.json()["error"]["message"] == levels.RULE_CODE_NEEDED, narrower
    assert patch([], code=owner.code()).status_code == 200
    assert patch([], ["meetings", "private"]).status_code == 200  # every meeting #private: free
    assert patch([], ["meetings"]).status_code == 400 and patch([], ["meetings"], code=owner.code()).status_code == 200


def test_a_bad_rule_is_refused_with_its_line(owner, gid):
    res = configure(owner, gid, config={"tag_rules": ["domain x.ch: #a", "folder Clients: #work"]})
    assert res.status_code == 422 and "tag rule line 2 (folder Clients: #work): folder rules need a paid Granola plan" in res.json()["error"]["message"]


# --- the files written with markers, before 2026-10-27 ---------------------------------------------------------------------


def test_the_migration_converts_only_the_files_loam_may_write(tmp_path):
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c)
        c.execute("ALTER TABLE meeting_file DROP COLUMN layout")  # as before migration 45
        rewind(c, 44)
        vault_id = c.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('ics', 'x', 'read', 'x', 'x')").lastrowid
        source = c.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'r', 'x')", (vault_id,)).lastrowid
        states = ("written", "edited", "detached", "removed", "too_large", "refused")
        for n, state in enumerate(states):
            item = c.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, ?, 'meeting', 'x', 'h', 'x')",
                             (source, f"k{n}")).lastrowid
            c.execute("INSERT INTO meeting_file (item_id, vault_id, path, content_hash, region_sha, state, at) VALUES (?, ?, 'p', 'h', 's', ?, 'x')",
                      (item, vault_id, state))
        c.commit()
        assert db.migrate(c, upto=45) == 45  # migration 45 alone runs again, not the later ones
        assert dict(c.execute("SELECT state, layout FROM meeting_file").fetchall()) == dict(zip(states, (1, 1, 2, 2, 2, 2)))


def test_a_file_with_markers_loam_wrote_is_converted_once_and_follows_granola_again(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    new = {p: github.read(p) for p in files(github)}
    marked(app, github, conn, vid, *new)
    assert meetings.START in github.read(ONE) and due(app, conn) == [vid]
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 5 and {p: github.read(p) for p in files(github)} == new  # as loam writes them today
    assert {(r["state"], r["layout"]) for r in rows(conn).values()} == {("written", 2)} and due(app, conn) == []
    assert said(owner, vid, "converted to the layout without the %% granola:start %% … %% granola:end %% lines") == 5
    file(app, vid)  # once
    assert commits(github) == before + 5
    changed(app, remote, gid, summary="- After the conversion")
    file(app, vid)
    assert "- After the conversion" in github.read(ONE) and rows(conn)[meeting_id(1)]["state"] == "written"


def test_a_file_with_markers_you_changed_loses_only_those_two_lines(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    two, three = "Transcripts/2026-10-19 Meeting 2.md", "Transcripts/2026-10-18 Meeting 3.md"
    marked(app, github, conn, vid, ONE, two, three)
    mine = {ONE: github.read(ONE).replace("- Nothing new", "- Nothing new, I'd say").replace("\n", "\r\n"),  # in loam's part, CRLF
            two: github.read(two).replace(f"{meetings.END}\n\n", f"{meetings.END}\nAn aside of mine.\n\n"),  # outside the markers
            three: github.read(three).replace(meetings.END + "\n", "")}  # one of the two gone: no pair, nothing taken out
    for path, text in mine.items():
        github.write(path, text)
    with db.write(conn):
        conn.execute("UPDATE meeting_file SET state = 'edited' WHERE path = ?", (ONE,))  # two's change isn't seen yet: `written`
    sync(app, vid)
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 2 and github.read(three) == mine[three]
    assert github.raw(ONE) == mine[ONE].replace(meetings.START + "\r\n", "").replace(meetings.END + "\r\n", "") and github.read(two) == unmarked(mine[two])
    kept = rows(conn)
    assert [(kept[meeting_id(n)]["state"], kept[meeting_id(n)]["layout"]) for n in (1, 2, 3)] == [("edited", 2), ("edited", 2), ("edited", 2)]
    converted = {p: github.read(p) for p in (ONE, two)}
    changed(app, remote, gid, n=1, summary="- Granola's new summary")
    changed(app, remote, gid, n=2, summary="- Granola's new summary")
    file(app, vid)
    assert commits(github) == before + 2 and {p: github.read(p) for p in (ONE, two)} == converted  # yours, never overwritten


def test_a_vault_connected_again_adopts_files_with_markers_then_converts_them(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    new = {p: github.read(p) for p in files(github)}
    two = "Transcripts/2026-10-19 Meeting 2.md"
    marked(app, github, conn, vid, ONE, two)
    github.write(two, mine := github.read(two).replace("- Nothing new", "- Mine"))
    owner.delete(f"{INT}/{vid}")
    vid = connect_vault(owner, github)
    assert granola.add(conn, vault_id=vid)[1] == "changed"
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 2 and {p: github.read(p) for p in files(github)} == new | {two: unmarked(mine)}
    kept = rows(conn)
    assert kept[meeting_id(2)]["state"] == "edited" and {r["state"] for k, r in kept.items() if k != meeting_id(2)} == {"written"}
    assert {r["layout"] for r in kept.values()} == {2} and due(app, conn) == []


def test_converting_takes_ten_files_a_job(app, remote, github, vid, conn, owner):
    for n in range(6, 16):
        remote.add(n, NOW - timedelta(days=1, hours=n))
    connect_granola(owner, app, remote, conn)
    file(app, vid)
    file(app, vid)
    marked(app, github, conn, vid, *files(github))  # 15 files
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 10 and due(app, conn) == [vid]
    file(app, vid)
    assert commits(github) == before + 15 and due(app, conn) == [] and not any(meetings.START in github.read(p) for p in files(github))


def test_marker_lines_under_the_transcript_heading_are_yours_on_adoption(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    github.write(ONE, github.read(ONE) + f"Ana: what are these?\n{meetings.START}\nquoted\n{meetings.END}\n")
    kept = github.raw(ONE)
    owner.delete(f"{INT}/{vid}")
    vid = connect_vault(owner, github)
    assert granola.add(conn, vault_id=vid)[1] == "changed"
    before = commits(github)
    file(app, vid)
    assert commits(github) == before and github.raw(ONE) == kept and rows(conn)[meeting_id(1)]["state"] == "written"


def loams_end_under_yours(github, path: str) -> str:
    """A file with markers whose END you took out, with an END line of yours under `## Transcript`."""
    github.write(path, github.read(path).replace(meetings.END + "\n", "") + f"Ana: the line reads\n{meetings.END}\nAlex: odd.\n")
    return github.raw(path)


def test_an_end_line_of_yours_under_the_transcript_heading_is_never_taken_for_loams(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    two = "Transcripts/2026-10-19 Meeting 2.md"
    marked(app, github, conn, vid, ONE, two)
    kept = {ONE: loams_end_under_yours(github, ONE)}
    sync(app, vid)
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 1 and github.raw(ONE) == kept[ONE]  # two only, converted
    assert (rows(conn)[meeting_id(1)]["state"], rows(conn)[meeting_id(1)]["layout"]) == ("edited", 2)
    marked(app, github, conn, vid, two)  # adopted, with the vault connected again: the same
    kept[two] = loams_end_under_yours(github, two)
    owner.delete(f"{INT}/{vid}")
    vid = connect_vault(owner, github)
    assert granola.add(conn, vault_id=vid)[1] == "changed"
    before = commits(github)
    file(app, vid)
    assert commits(github) == before and {p: github.raw(p) for p in kept} == kept and rows(conn)[meeting_id(2)]["state"] == "edited"


def test_markers_you_took_out_yourself_leave_the_file_loams_or_yours_as_it_reads(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    two, three = "Transcripts/2026-10-19 Meeting 2.md", "Transcripts/2026-10-18 Meeting 3.md"
    marked(app, github, conn, vid, ONE, two, three)
    github.write(ONE, unmarked(github.read(ONE)) + f"Ana: what are these?\n{meetings.START}\nquoted\n{meetings.END}\n")  # yours, under the heading
    github.write(two, unmarked(github.read(two)).replace("- Nothing new", "- Mine"))
    github.write(three, unmarked(github.read(three)))
    sync(app, vid)
    changed(app, remote, gid, n=3, summary="- Changed meanwhile")  # three still reads as loam wrote it then: written again
    kept = {p: github.raw(p) for p in (ONE, two)}
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 1 and {p: github.raw(p) for p in (ONE, two)} == kept  # nothing to convert: no commit
    assert "- Changed meanwhile" in github.read(three) and meetings.START not in github.read(three)
    assert [(rows(conn)[meeting_id(n)]["state"], rows(conn)[meeting_id(n)]["layout"]) for n in (1, 2, 3)] == [("written", 2), ("edited", 2), ("written", 2)]
    changed(app, remote, gid, n=1, summary="- Still loam's")
    changed(app, remote, gid, n=2, summary="- Still loam's")
    file(app, vid)
    assert github.raw(ONE).endswith(f"- Still loam's\n\n## Notes\n\n_None._\n\n## Transcript\n\nAna: what are these?\n{meetings.START}\nquoted\n{meetings.END}\n")
    assert github.raw(two) == kept[two]


def test_an_old_file_with_a_transcript_heading_in_its_summary_is_converted_and_one_cut_short_is_taken_as_converted(app, remote, github, vid, gid,
                                                                                                                      conn):
    changed(app, remote, gid, summary="- Nothing new\n## Transcript\n- More")
    file(app, vid)
    new = github.raw(ONE)
    old = (f"---\ngranola_id: {meeting_id(1)}\ntype: meeting\ndate: 2026-10-20\ntags: []\n---\n%% granola:start %%\n# Meeting 1\n\n"
           f"**When:** 2026-10-20 12:00\n**With:** Alex ({ME})\n**Granola:** [Open in Granola](https://notes.granola.ai/d/{meeting_id(1)})\n\n"
           "## Summary\n\n- Nothing new\n## Transcript\n- More\n\n## Notes\n\n_None._\n%% granola:end %%\n\n## Transcript\n\n")  # as 1e79a7d wrote it
    github.write(ONE, old)
    sha = meetings.sha(old.split(meetings.START + "\n")[1].split("\n" + meetings.END)[0])

    def as_migration_45_left_it():
        with db.write(conn):
            conn.execute("UPDATE meeting_file SET layout = 1, region_sha = ? WHERE path = ?", (sha, ONE))
    as_migration_45_left_it()
    sync(app, vid)
    before = commits(github)
    file(app, vid)
    assert commits(github) == before + 1 and github.raw(ONE) == new and (rows(conn)[meeting_id(1)]["state"], rows(conn)[meeting_id(1)]["layout"]) == ("written", 2)
    as_migration_45_left_it()  # pushed, and loam stopped before it noted so
    file(app, vid)
    assert commits(github) == before + 1 and (rows(conn)[meeting_id(1)]["state"], rows(conn)[meeting_id(1)]["layout"]) == ("written", 2)


def test_a_file_that_isnt_utf8_is_left_as_it_is_and_the_others_go_on(app, owner, remote, github, vid, gid, conn):
    file(app, vid)
    github.pull()
    (github.mac / ONE).write_bytes(github.raw(ONE).encode() + b"Ana: caf\xe9\n")  # Latin-1, from some other tool
    github.commit()
    sync(app, vid)
    kept = github.raw(ONE)
    changed(app, remote, gid, n=1, summary="- Again")
    changed(app, remote, gid, n=2, summary="- Meeting 2 goes on")
    file(app, vid)
    changed(app, remote, gid, n=1, summary="- And again")
    file(app, vid)
    assert github.raw(ONE) == kept and "- Meeting 2 goes on" in github.read("Transcripts/2026-10-19 Meeting 2.md")
    assert rows(conn)[meeting_id(1)]["state"] == "detached" and said(owner, vid, "isn't UTF-8; loam leaves it as it is") == 1
