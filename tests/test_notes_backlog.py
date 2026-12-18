"""The notes you had, at your pace (#95, loam.notes_backlog): after Make it intelligent, you choose whether the curator
works through the notes you had, and how fast. New notes and articles come first; a note from before proposes no
follow-ups and logs no contacts, whatever the curator reports; a failed run, a paused curator and the daily run limit
leave a state that continues; and the counts match what a run is served. No agent runs: each run is its calls, with
its own token. Every note and name is made up."""

import subprocess

import pytest

from fake_vault import REAL_GIT
from test_ingest import add as queue, article
from test_integrations import sync
from test_make_intelligent import press, ready, write  # noqa: F401 (ready: a fixture)
from test_mcp import bearer, run_as
from test_notes_organise import curator_of, propose, state as organise_state
from test_setup_agents import FAKE, NAME, conn, notes as start, orchestrator, settings  # noqa: F401 (fixtures)
from test_vault_local import folder_of, put
from loam import ingest, knowledge_setup, notes_backlog
from loam.integrations import vault

UI = "/ui/api"
API = "/api/v1"
MINE = "Daily/2026-12-01.md"  # `ready`'s note, there before


def backlog(owner, base: int) -> dict:
    r = owner.get(f"{UI}/vaults/{base}/backlog")
    assert r.status_code == 200, r.text
    return r.json()


def pace(owner, base: int, value) -> dict:
    r = owner.put(f"{UI}/vaults/{base}/backlog", json={"pace": value})
    assert r.status_code == 200, r.text
    return r.json()


def job(conn):
    return ingest._reader_job(conn, there=False)


def served(run, name: str) -> list[dict]:
    r = run.get(f"{API}/ingest/inputs", params={"job": name})
    assert r.status_code == 200, r.text
    return r.json()["sources"]


def report(run, job_id: int, sources: list[dict], **more) -> None:
    body = [({"vault_id": s["vault_id"], "path": s["path"]} if s["kind"] == "note" else {"document_id": s["document_id"]})
            | {"sha": s["sha"], "outcome": "filed"} | more for s in sources]
    r = run.post(f"{API}/ingest/{job_id}", json={"sources": body})
    assert r.status_code == 200, r.text


def end(run, status: str = "ok") -> None:
    r = run.post(f"{API}/runs/{run.run_id}/end", json={"status": status})
    assert r.status_code == 200, r.text


def asked(conn, agent_id: int) -> int:
    """The open one-off filing tasks the backlog gave the curator."""
    return conn.execute("SELECT count(*) FROM goal WHERE assignee_id = ? AND title = ? AND recur_freq IS NULL AND done_date IS NULL",
                        (agent_id, knowledge_setup.FILING_TITLE)).fetchone()[0]


def done_task(conn, agent_id: int) -> None:
    """The curator marks its one-off filing tasks done, as its soul says at the end of a run."""
    conn.execute("UPDATE goal SET done_date = '2026-12-18' WHERE assignee_id = ? AND title = ? AND recur_freq IS NULL",
                 (agent_id, knowledge_setup.FILING_TITLE))
    conn.commit()


@pytest.fixture
def mixed(owner, app, settings, ready) -> int:
    """`ready`'s base with eight notes from before: five to work through, one empty, one #private, one too large to
    read; then made intelligent."""
    for n in range(4):
        write(owner, ready, f"Ideas/Idea {n}.md", f"Idea number {n}, about the garden.\n")
    write(owner, ready, "Ideas/Empty.md", "---\ntitle: Nothing yet\n---\n")
    write(owner, ready, "Diary/Secret.md", "Mine alone. #private\n")
    folder = folder_of(settings, ready)
    (folder / "Big.md").write_text("A long line about the garden. " * (vault.NOTE_MAX // 30 + 10))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "loam (me)", "GIT_AUTHOR_EMAIL": "loam@localhost",
           "GIT_COMMITTER_NAME": "loam (me)", "GIT_COMMITTER_EMAIL": "loam@localhost"}
    for args in (("add", "-A"), ("commit", "-q", "-m", "A long note")):
        subprocess.run([REAL_GIT, *args], cwd=folder, check=True, capture_output=True, env=env)
    sync(app, ready)
    done = press(owner, ready)
    assert done.status_code == 200 and done.json()["complete"], done.text
    return ready


def curator_run(app, owner, conn):
    orch = bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])
    return orch, curator_of(app, owner, conn)


def test_the_counts_say_what_stays_out_and_match_what_runs_are_served(owner, app, conn, mixed):
    """Criteria 1 and 3, and the counts without an agent: notes, empty, too large, #private, the evenings each pace
    takes; with "now" chosen, the runs are served exactly the notes counted, and finish without you."""
    got = backlog(owner, mixed)
    assert got["available"] and got["pace"] is None and not got["chosen"]
    assert {k: got[k] for k in ("notes", "empty", "private", "too_large", "done", "left")} == \
        {"notes": 8, "empty": 1, "private": 1, "too_large": 1, "done": 0, "left": 5}
    assert got["evenings"] == {"5": 1, "10": 1, "20": 1} and got["suggested"] == "now" and got["now_max"] == notes_backlog.NOW_MAX
    # Only new and changed notes: nothing from before is served
    assert [e["path"] for _, _, e in ingest.pending(conn, conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone(), job(conn))[0]] == []
    orch, agent = curator_run(app, owner, conn)
    conn.execute("UPDATE ingest_job SET cap = 2")
    conn.commit()
    now = pace(owner, mixed, "now")
    assert now["pace"] == "now" and asked(conn, agent.id) == 1  # a run is asked for at once
    seen: list[str] = []
    for _ in range(5):  # each run takes its cap; the end of one asks for the next, until none is left
        run = run_as(app, owner, orch, agent)
        batch = served(run, job(conn)["name"])
        assert all(s["from_before"] for s in batch)
        report(run, job(conn)["id"], batch)
        seen += [s["path"] for s in batch]
        done_task(conn, agent.id)
        end(run)
        if not backlog(owner, mixed)["left"]:
            break
        assert asked(conn, agent.id) == 1
    assert sorted(seen) == sorted([MINE] + [f"Ideas/Idea {n}.md" for n in range(4)])
    got = backlog(owner, mixed)
    assert (got["done"], got["left"], got["run"]) == (5, 0, None) and asked(conn, agent.id) == 0


def drain(run, job_row) -> list[dict]:
    """Every batch the run is given, each reported as it comes, as a run does: what it was served, in order."""
    out = []
    while batch := served(run, job_row["name"]):
        report(run, job_row["id"], batch)
        out += batch
    return out


def test_new_notes_and_articles_come_first_and_the_backlog_gets_the_places_left_up_to_the_days_pace(owner, app, conn, mixed):
    """Criterion 4: during the backlog, a new note and an article you queued are served ahead of it; the notes from
    before take what the cap leaves, and no more than the day's pace, over however many runs."""
    pace(owner, mixed, 5)
    conn.execute("UPDATE ingest_job SET cap = 3, backlog_pace = 3")  # three a day, to see the day's pace bind before the backlog ends
    conn.commit()
    write(owner, mixed, "Fresh/New thought.md", "A new thought about the shed.\n")
    queue(owner, article(conn, owner), "For the shed")
    orch, agent = curator_run(app, owner, conn)
    run = run_as(app, owner, orch, agent)
    first = drain(run, job(conn))
    assert len(first) == 3
    assert {s.get("path", s["kind"]) for s in first[:2]} == {"Fresh/New thought.md", "article"} and not any(s.get("from_before") for s in first[:2])
    assert first[2]["from_before"]
    end(run)
    run = run_as(app, owner, orch, agent)  # the same day: 1 of today's 3 is done, so two more, though the backlog has four
    second = drain(run, job(conn))
    assert len(second) == 2 and all(s["from_before"] for s in second)
    write(owner, mixed, "Fresh/Later.md", "Another new thought.\n")  # a new note still comes: the pace is the backlog's
    assert [s["path"] for s in served(run, job(conn)["name"])] == ["Fresh/Later.md"]
    end(run)
    got = backlog(owner, mixed)
    assert (got["done"], got["left"], got["pace"], got["evenings"]["5"]) == (3, 2, 3, 1)


def test_follow_ups_and_contact_moments_from_a_note_from_before_are_dropped(owner, app, conn, mixed):
    """Criterion 5: whatever the curator reports, a note from before makes no Inbox entry and logs no contact; a new
    note does both."""
    pace(owner, mixed, "now")
    write(owner, mixed, "Fresh/Call.md", "Call Ana about the shed.\n")
    conn.execute("UPDATE agent SET can_assigned = 0, can_read = 1, can_contacts = 1, clearance = 'private' WHERE name = 'Curator'")
    conn.commit()
    orch, agent = curator_run(app, owner, conn)
    run = run_as(app, owner, orch, agent)
    batch = served(run, job(conn)["name"])
    old = next(s for s in batch if s.get("from_before"))
    new = next(s for s in batch if s["path"] == "Fresh/Call.md")
    before = conn.execute("SELECT count(*) FROM unplanned").fetchone()[0]
    report(run, job(conn)["id"], [old, new], followups=[{"title": "Water the beds"}])
    assert conn.execute("SELECT count(*) FROM unplanned").fetchone()[0] == before + 1
    assert [r[0] for r in conn.execute("SELECT key FROM unplanned WHERE source = ?", (ingest.FOLLOWUPS,))] == \
        [ingest.followup_key(mixed, "Fresh/Call.md", "Water the beds")]
    moment = {"name": "Ana Example", "text": "Talked about the garden.", "tag": "personal"}
    dropped = run.post(f"{API}/contacts/moments", json=moment | {"source": {"kind": "note", "vault_id": mixed, "path": old["path"], "sha": old["sha"]}})
    assert dropped.status_code == 200 and dropped.json()["dropped"] and not dropped.json()["added"], dropped.text
    # a sha that isn't the one it read changes nothing: the note at its path now is from before
    lied = run.post(f"{API}/contacts/moments", json=moment | {"source": {"kind": "note", "vault_id": mixed, "path": old["path"], "sha": "0" * 40}})
    assert lied.status_code == 200 and lied.json()["dropped"]
    assert conn.execute("SELECT count(*) FROM contact").fetchone()[0] == 0
    kept = run.post(f"{API}/contacts/moments", json=moment | {"source": {"kind": "note", "vault_id": mixed, "path": new["path"], "sha": new["sha"]}})
    assert kept.status_code == 201 and kept.json()["added"], kept.text
    # the same follow-up from a note from before the curator added a link to first: still dropped
    unplanned_rows = conn.execute("SELECT count(*) FROM unplanned").fetchone()[0]
    other = next(s for s in batch if s.get("from_before") and s["path"] != old["path"])
    added = run.patch(f"{API}/vaults/{mixed}/notes/{other['path']}", json={"append": "\n\n### Related to\n- [[Garden]]\n"})
    assert added.status_code == 200, added.text
    report(run, job(conn)["id"], [other], followups=[{"title": "Prune the hedge"}])
    assert conn.execute("SELECT count(*) FROM unplanned").fetchone()[0] == unplanned_rows


def test_a_failed_run_a_paused_curator_and_the_daily_limit_each_leave_a_state_that_continues(owner, app, conn, mixed):
    """A run that fails is said, with Try again, and its notes wait; a paused curator, and one at its daily run limit,
    ask for no run and go on once that changes; a run that stops early reports nothing for the note it was on, which
    comes again."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    first = served(run, job(conn)["name"])
    end(run, "failed")  # nothing reported
    got = backlog(owner, mixed)
    assert (got["run"], got["left"]) == ("failed", 5)
    done_task(conn, agent.id)
    pace(owner, mixed, "now")  # Try again
    assert asked(conn, agent.id) == 1 and backlog(owner, mixed)["run"] == "asked"
    run = run_as(app, owner, orch, agent)
    assert served(run, job(conn)["name"])[0]["path"] == first[0]["path"]  # the note it was on comes again
    report(run, job(conn)["id"], first[:1])
    # stops early: the rest of the batch unreported, no failure
    done_task(conn, agent.id)
    conn.execute("UPDATE agent SET state = 'paused' WHERE id = ?", (agent.id,))
    conn.commit()
    assert orch.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200  # a paused agent's run is ended for it
    assert asked(conn, agent.id) == 0 and backlog(owner, mixed)["run"] == "paused"  # paused: no run asked
    assert backlog(owner, mixed)["left"] == 4
    conn.execute("UPDATE agent SET state = 'enabled', max_runs_per_day = 2 WHERE id = ?", (agent.id,))
    conn.commit()
    assert backlog(owner, mixed)["run"] == "capped"  # two runs today: the limit
    pace(owner, mixed, "now")
    assert asked(conn, agent.id) == 0  # nothing asked while capped: it goes on in the evenings
    conn.execute("UPDATE agent SET max_runs_per_day = 20 WHERE id = ?", (agent.id,))
    conn.commit()
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    batch = served(run, job(conn)["name"])
    assert first[0]["path"] not in [s["path"] for s in batch] and len(batch) == 4


def test_a_run_that_reports_no_note_from_before_asks_for_no_other(owner, app, conn, mixed):
    """No loop: a run that ends without a note from before reported asks for nothing more, however many are left."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    served(run, job(conn)["name"])
    done_task(conn, agent.id)
    end(run)
    assert asked(conn, agent.id) == 0 and backlog(owner, mixed)["left"] == 5


def test_stop_then_a_pace_later_never_does_a_finished_note_again_and_an_edited_note_is_new(owner, app, conn, mixed):
    """Criteria 6 and 7: Stop empties the backlog; a pace chosen later goes on without what's done; a note you edit
    leaves the backlog and is a new note; with only new and changed notes, the rest stay as they are."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    batch = served(run, job(conn)["name"])
    report(run, job(conn)["id"], batch[:2])
    done_task(conn, agent.id)
    stopped = pace(owner, mixed, "new")
    end(run)
    assert stopped["pace"] is None and stopped["chosen"] and asked(conn, agent.id) == 0
    run = run_as(app, owner, orch, agent)
    assert served(run, job(conn)["name"]) == []  # stopped: nothing from before
    end(run)
    # an edit makes a note from before a new one: served, without from_before, and out of the counts
    etag = owner.get(f"{UI}/vaults/{mixed}/notes/Ideas/Idea 3.md").json()["etag"]
    assert put(owner, mixed, "Ideas/Idea 3.md", "Idea number 3, about the garden.\nAnd the shed.\n", etag).status_code == 200
    got = backlog(owner, mixed)
    assert (got["done"], got["left"]) == (2, 2)
    run = run_as(app, owner, orch, agent)
    assert [(s["path"], s.get("from_before")) for s in served(run, job(conn)["name"])] == [("Ideas/Idea 3.md", None)]
    end(run)
    pace(owner, mixed, 10)
    run = run_as(app, owner, orch, agent)
    later = served(run, job(conn)["name"])
    assert {s["path"] for s in later if s.get("from_before")}.isdisjoint({s["path"] for s in batch[:2]})
    assert len([s for s in later if s.get("from_before")]) == 2


def test_all_of_them_now_is_refused_above_its_limit(owner, app, conn, mixed, monkeypatch):
    monkeypatch.setattr(notes_backlog, "NOW_MAX", 4)
    r = owner.put(f"{UI}/vaults/{mixed}/backlog", json={"pace": "now"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "too_many")
    assert backlog(owner, mixed)["suggested"] == notes_backlog.SUGGESTED
    assert owner.put(f"{UI}/vaults/{mixed}/backlog", json={"pace": 7}).status_code == 422


def test_imported_notes_join_the_notes_from_before_at_the_pace_chosen(owner, app, conn, mixed, monkeypatch):
    """ADR 0072's amendment: an import into an intelligent base is never new material; with no pace the notes stay as
    they are, with one they're worked through at it, "now" with the curator paused says they wait for it, and "now"
    with more than NOW_MAX left becomes 10 each evening."""
    import io
    import zipfile

    def imported(files: dict[str, str]) -> dict:
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for p, t in files.items():
                z.writestr(p, t)
        upload = {"zip": ("notes.zip", data.getvalue(), "application/zip")}
        preview = owner.post(f"{UI}/vaults/{mixed}/import", params={"preview": "true"}, files=upload)
        assert preview.status_code == 200, preview.text
        r = owner.post(f"{UI}/vaults/{mixed}/import", params={"plan": preview.json()["plan"]}, files=upload)
        assert r.status_code == 200, r.text
        return r.json()

    curator = conn.execute("SELECT * FROM agent WHERE name = 'Curator'").fetchone()
    got = imported({"Imported/One.md": "One imported thought.\n", "Imported/Two.md": "Two imported thoughts.\n"})
    assert got["curator"] and got["pace"] is None
    assert ingest.pending(conn, curator, job(conn))[0] == [] and backlog(owner, mixed)["left"] == 7
    conn.execute("UPDATE agent SET state = 'paused' WHERE id = ?", (curator["id"],))
    conn.commit()
    pace(owner, mixed, "now")
    got = imported({"Imported/Paused.md": "While it rests.\n"})
    assert got["pace"] == "later" and asked(conn, curator["id"]) == 0  # not "now": no run is asked while it's paused
    conn.execute("UPDATE agent SET state = 'enabled' WHERE id = ?", (curator["id"],))
    conn.commit()
    monkeypatch.setattr(notes_backlog, "NOW_MAX", 8)
    pace(owner, mixed, "now")
    got = imported({"Imported/Three.md": "Three.\n", "Imported/Four.md": "Four.\n"})
    assert got["pace"] == notes_backlog.SUGGESTED and backlog(owner, mixed)["pace"] == notes_backlog.SUGGESTED
    found, _, b = ingest.pending(conn, curator, job(conn))
    assert b.left == 10 and len(found) == 10 and {e["path"] for _, _, e in found} >= {"Imported/Three.md", "Imported/Four.md"}


def test_a_note_the_curator_added_to_after_its_place_was_proposed_is_still_organised(owner, app, conn, mixed):
    """#94 and #95 together: the curator working through your notes between the proposal and Organise adds to a note;
    that's no change of yours, so it moves all the same, with what was added."""
    agent = curator_of(app, owner, conn)
    propose(agent, mixed, {})
    orch = bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])
    run = run_as(app, owner, orch, agent)
    added = run.patch(f"{API}/vaults/{mixed}/notes/Ideas/Idea 0.md", json={"append": "\n\n### Related to\n- [[Garden]]\n"})
    assert added.status_code == 200, added.text
    got = organise_state(owner, mixed)
    assert got["state"] == "ready" and "Ideas/Idea 0.md" not in [x["path"] for x in got["left"]]
    assert "Ideas/Idea 0.md" in [n["path"] for f in got["folders"] for n in f["notes"]]
    # yours, it's left out, as before
    etag = owner.get(f"{UI}/vaults/{mixed}/notes/Ideas/Idea 1.md").json()["etag"]
    assert put(owner, mixed, "Ideas/Idea 1.md", "Idea number 1, changed by me.\n", etag).status_code == 200
    assert "Ideas/Idea 1.md" in [x["path"] for x in organise_state(owner, mixed)["left"]]


def test_a_finished_note_renamed_or_moved_is_not_done_again(owner, app, conn, mixed):
    """A note from before, worked through, then renamed by you: still done, never served again."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    batch = served(run, job(conn)["name"])
    report(run, job(conn)["id"], batch[:1])
    end(run)
    moved = owner.patch(f"{UI}/vaults/{mixed}/notes/{batch[0]['path']}", json={"rename": "Archive/Renamed.md"})
    assert moved.status_code == 200, moved.text
    got = backlog(owner, mixed)
    assert (got["done"], got["left"]) == (1, 4)
    run = run_as(app, owner, orch, agent)
    assert "Archive/Renamed.md" not in [s["path"] for s in served(run, job(conn)["name"])]



def test_any_version_of_a_note_from_before_reported_makes_no_to_do(owner, app, conn, mixed):
    """`finish` drops a note from before's follow-ups by the version the run says it read or the one there now: one the
    curator added to, reported at its new version (agents' additions lead back to before); one reported at a made-up
    version (the one there now is from before); and one you edited after it was served, reported at the version served
    (the run read that)."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, "now")
    run = run_as(app, owner, orch, agent)
    added, made_up, edited = [s for s in served(run, job(conn)["name"]) if s.get("from_before")][:3]
    assert run.patch(f"{API}/vaults/{mixed}/notes/{added['path']}", json={"append": "\n\n### Related to\n- [[Garden]]\n"}).status_code == 200
    added = added | {"sha": owner.get(f"{UI}/vaults/{mixed}/notes/{added['path']}").json()["etag"]}
    etag = owner.get(f"{UI}/vaults/{mixed}/notes/{edited['path']}").json()["etag"]
    assert put(owner, mixed, edited["path"], "Changed by me after it was served.\n", etag).status_code == 200
    for s, sha in ((added, added["sha"]), (made_up, "f" * 40), (edited, edited["sha"])):
        report(run, job(conn)["id"], [s | {"sha": sha}], followups=[{"title": f"Water the beds ({s['path']})"}])
        assert conn.execute("SELECT count(*) FROM unplanned WHERE source = ?", (ingest.FOLLOWUPS,)).fetchone()[0] == 0, s["path"]


def test_a_run_that_used_up_the_days_pace_asks_for_no_other(owner, app, conn, mixed):
    """`ended`: notes from before still wait, but today's are done, so the next run is the evening's, not one now."""
    orch, agent = curator_run(app, owner, conn)
    pace(owner, mixed, 5)
    conn.execute("UPDATE ingest_job SET backlog_pace = 2")  # two a day: the day's pace is used up before the backlog is
    conn.commit()
    run = run_as(app, owner, orch, agent)
    assert len(drain(run, job(conn))) == 2
    end(run)
    assert backlog(owner, mixed)["left"] == 3 and asked(conn, agent.id) == 0


def test_working_through_now_runs_under_the_repeating_filing_tasks_ceiling(owner, app, conn, mixed):
    """The one-off filing task "now" asks for reads no more than the evening's: it has the repeating one's ceiling."""
    from loam import levels
    curator = conn.execute("SELECT id FROM agent WHERE name = 'Curator'").fetchone()["id"]
    conn.execute("UPDATE goal SET ceiling = ? WHERE assignee_id = ? AND title = ? AND recur_freq IS NOT NULL",
                 (levels.rank("restricted"), curator, knowledge_setup.FILING_TITLE))
    conn.commit()
    pace(owner, mixed, "now")
    assert [r[0] for r in conn.execute("SELECT ceiling FROM goal WHERE assignee_id = ? AND title = ? AND recur_freq IS NULL",
                                       (curator, knowledge_setup.FILING_TITLE))] == [levels.rank("restricted")]


def test_a_meeting_loam_filed_renamed_by_hand_is_never_a_note_to_work_through(owner, app, conn, ready):
    """A Granola meeting note keeps its granola_id when you rename it: still loam's, never one of your notes, whatever
    the pace (meeting_file keeps the path loam wrote until the meeting changes)."""
    write(owner, ready, "Meetings/Standup.md", "---\ngranola_id: gr-standup-1\ntype: meeting\n---\nA meeting loam filed.\n")
    source = conn.execute("SELECT source_id FROM item WHERE remote_key = 'Meetings/Standup.md'").fetchone()[0]
    meeting = conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, 'gr-standup-1', 'meeting', 'Standup', 'h', 'x')",
                           (source,)).lastrowid
    conn.execute("INSERT INTO meeting_file (item_id, vault_id, path, content_hash, region_sha, state, at) VALUES (?, ?, 'Meetings/Standup.md', 'h', 'x', 'written', 'x')",
                 (meeting, ready))
    conn.commit()
    assert press(owner, ready).json()["complete"]
    pace(owner, ready, 5)
    assert backlog(owner, ready)["notes"] == 1  # yours alone: MINE
    assert owner.patch(f"{UI}/vaults/{ready}/notes/Meetings/Standup.md", json={"rename": "Meetings/Monday standup.md"}).status_code == 200
    got = backlog(owner, ready)
    assert (got["notes"], got["left"]) == (1, 1)
    orch, agent = curator_run(app, owner, conn)
    run = run_as(app, owner, orch, agent)
    assert [s["path"] for s in served(run, job(conn)["name"])] == [MINE]
