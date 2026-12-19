"""A note's Reader sources outside the ingest's ledger (loam.note_reading, ADR 0073, #119): a note write's `from_reading`
recorded with its commit, `sources()` merging it with the ledger, and the one-time backfill matched by title. Every note
and document here is made up."""

import json
from datetime import UTC, datetime

import pytest

from test_ingest import (API, ARTICLE, NOW, PASSAGE, R, RATES, RESULTING, UI, article, clear, conn,  # noqa: F401
                         filed_with_a_note_made_one_changed_and_a_question, note, orchestrator, reader_curator, remote, run, run_level, setup,
                         set_level, shortly, sources_of, work)
from test_mcp import bearer, goal, run_as
from loam import cli, db, goals, ingest, note_reading, reading
from loam.integrations import store

NEW = "Knowledge/Concepts/Priors.md"


# --- the matcher, alone ------------------------------------------------------------------------------------------------


def titles(*named: tuple[str, str]) -> dict[str, list[str]]:
    """normalised title → its documents, as listing builds it, from (title, id) pairs."""
    out: dict[str, list[str]] = {}
    for title, doc_id in named:
        if t := note_reading.normalised(title):
            out.setdefault(t, []).append(doc_id)
    return out


LIBRARY = titles(("On base rates", "a"), ("On base rates, revisited", "b"), ("Base rates", "c"), ("Twice told tales", "d"), ("Twice Told Tales", "e"),
                 ("Café society notes", "f"), ("Don't panic, a guide", "g"), ("", "h"))


def test_a_citation_that_is_the_title_matches_it():
    assert note_reading.matched("On base rates", LIBRARY) == ["a"]
    assert note_reading.matched("Base rates", LIBRARY) == ["c"]  # short, but the whole citation


@pytest.mark.parametrize("after", [",", ".", ";", ":", ")", " (", " —", " –", " -", " |", ""])
def test_a_citation_that_starts_with_the_title_at_a_boundary_matches_it(after):
    assert note_reading.matched(f"On base rates{after} A. Writer, saved 2026-05-02" if after else "On base rates", LIBRARY) == ["a"]


@pytest.mark.parametrize("citation", ["On base rates and priors", "On base ratesmanship", "Notes on On base rates", "See: On base rates",
                                      "On base rates(2024)", "On base rates 2"])
def test_a_title_later_in_the_line_or_with_other_words_after_it_is_no_match(citation):
    assert note_reading.matched(citation, LIBRARY) is None


@pytest.mark.parametrize("citation", ["  ON BASE   RATES,  A.  Writer ", "**“On base rates”**, A. Writer", "_On base rates_", "[On base rates](https://example.org/a)",
                                      "«On base rates» — example.org"])
def test_case_whitespace_quotes_emphasis_and_links_dont_count(citation):
    assert note_reading.matched(citation, LIBRARY) == ["a"]


def test_unicode_forms_and_apostrophes_are_one():
    assert note_reading.matched("Café society notes, A. Writer", LIBRARY) == ["f"]  # decomposed é
    assert note_reading.matched("Don’t panic, a guide", LIBRARY) == ["g"]  # a curly apostrophe for the title's straight one


def test_a_short_title_matches_only_the_whole_citation():
    assert note_reading.matched("Base rates, A. Writer", LIBRARY) is None


def test_the_longest_nested_title_wins():
    assert note_reading.matched("On base rates, revisited — A. Writer", LIBRARY) == ["b"]
    assert note_reading.matched("On base rates, A. Writer", LIBRARY) == ["a"]


def test_a_title_two_documents_have_is_both_ambiguous_and_one_with_no_title_matches_nothing():
    assert note_reading.matched("Twice told tales, A. Writer", LIBRARY) == ["d", "e"]
    assert note_reading.matched("", LIBRARY) is None and "" not in LIBRARY


def test_citations_are_the_frontmatters_sources_and_the_source_sections_items():
    text = ("---\ntitle: X\n---\nBody.\n\n```\n### Source\n- In code, not read\n```\n### Source\n- One, A. Writer\n\n* Two\n+ Three\n1. Four\n"
            "### Sources\nFive\n## Next\nNot a source.\n")
    assert note_reading.citations({"sources": ["Zero", 3, "  "]}, text) == ["Zero", "One, A. Writer", "Two", "Three", "Four", "Five"]
    assert note_reading.citations({"sources": "Only one"}, "No sections.\n") == ["Only one"]
    assert note_reading.citations({}, "### Related to\n- [[X]]\n") == []


# --- a write names its documents ---------------------------------------------------------------------------------------


def rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM note_reading ORDER BY id")]


def logged(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM note_log").fetchone()[0]


def head(owner, work) -> str:
    return owner.get(f"{UI}/vaults/{work}/changes", params={"limit": 1}).json()["changes"][0]["sha"]


def highlight_of(owner, doc: str) -> str:
    return owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]


def test_write_note_records_the_document_with_its_run_and_commit_and_the_note_leads_back_to_it(owner, conn, work, run, reader_curator):
    doc = article(conn, owner, (PASSAGE,))
    mark = highlight_of(owner, doc)
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": note("Priors", "concept", ["Resulting", "Base rates"]),
                                                           "from_reading": [{"document_id": doc, "highlights": [mark]}]})
    assert r.status_code == 201, r.text
    commit = conn.execute("SELECT commit_sha FROM note_log WHERE path = ?", (NEW,)).fetchone()[0]
    [row] = rows(conn)
    assert (row["vault_id"], row["path"], row["document_id"], row["title"], json.loads(row["highlights_json"]), row["agent_id"], row["run_id"], row["commit_sha"]) == (
        work, NEW, doc, "An article on base rates", [mark], reader_curator.id, run.run_id, commit)
    assert commit == head(owner, work)
    assert shortly(sources_of(owner, work, NEW)) == [("article", None, doc, "An article on base rates", mark, False)]
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    assert shortly(sources_of(owner, work, NEW)) == [("article", None, doc, "An article on base rates", None, True)]  # by the recorded title


def test_edit_note_and_append_note_record_it_too_and_a_write_that_changes_nothing_records_nothing(owner, conn, work, run):
    doc = article(conn, owner)
    now = run.get(f"{API}/vaults/{work}/notes/{RESULTING}").json()
    r = run.patch(f"{API}/vaults/{work}/notes/{RESULTING}", json={"edits": [{"old": "Judging a decision", "new": "Judging a call"}], "etag": now["etag"],
                                                                 "from_reading": [{"document_id": doc}]})
    assert r.status_code == 200, r.text
    r = run.patch(f"{API}/vaults/{work}/notes/Knowledge/log.md", json={"append": "- filed", "from_reading": [{"document_id": doc}, {"document_id": doc}]})
    assert r.status_code == 200, r.text
    assert [(x["path"], x["document_id"], x["run_id"]) for x in rows(conn)] == [(RESULTING, doc, run.run_id), ("Knowledge/log.md", doc, run.run_id)]  # named twice: once
    now = run.get(f"{API}/vaults/{work}/notes/{RESULTING}").json()
    r = run.put(f"{API}/vaults/{work}/notes/{RESULTING}", json={"body": now["body"], "etag": now["etag"], "from_reading": [{"document_id": doc}]})
    assert r.status_code == 200, r.text
    assert len(rows(conn)) == 2


def test_an_unknown_document_a_foreign_highlight_or_no_reading_scope_is_refused_and_nothing_is_written(app, owner, conn, work, run):
    made = owner.post(f"{UI}/agents", json={"name": "writer", "scopes": ["write"], "vault_grants": [{"vault_id": work, "level": "write"}]})
    writer = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])  # writes the vault, can't read the Reader
    doc, other = article(conn, owner, (PASSAGE,)), article(conn, owner, ("Write the base rate down first.",), title="Another article")
    before, audit = head(owner, work), logged(conn)
    body = {"body": note("Priors", "concept", ["Resulting", "Base rates"])}
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json=body | {"from_reading": [{"document_id": "z" * 24}]})
    assert r.status_code == 422 and "no such document" in r.json()["error"]["message"]
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json=body | {"from_reading": [{"document_id": doc, "highlights": [highlight_of(owner, other)]}]})
    assert r.status_code == 422 and "no such highlight" in r.json()["error"]["message"]
    r = run.patch(f"{API}/vaults/{work}/notes/Knowledge/log.md", json={"append": "- x", "from_reading": [{"document_id": "z" * 24}]})
    assert r.status_code == 422
    r = writer.put(f"{API}/vaults/{work}/notes/{NEW}", json=body | {"from_reading": [{"document_id": doc}]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope"
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json=body | {"from_reading": [{"document_id": "Not an id"}]})
    assert r.status_code == 422
    assert (head(owner, work), logged(conn), rows(conn)) == (before, audit, [])
    assert run.get(f"{API}/vaults/{work}/notes/{NEW}").status_code == 404


def test_naming_a_document_raises_the_run_to_your_readings_level(owner, conn, work, run):
    """A write that names a document read your library, as the reading tools do: the run is raised to its level
    (restricted) before anything is written, so what it wrote from it can't go to a vault below that (Work lowered to
    standard here, where a write alone leaves the run at standard)."""
    set_level(owner, work, "standard")
    doc = article(conn, owner)
    before = head(owner, work)
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": note("Priors", "concept", ["Resulting", "Base rates"]), "from_reading": [{"document_id": doc}]})
    assert r.status_code == 403 and r.json()["error"]["code"] == "level", r.text
    assert tuple(conn.execute("SELECT level, level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()) == (1, "your reading library")
    assert (head(owner, work), rows(conn)) == (before, [])


def test_a_write_that_names_no_document_leaves_the_run_as_it_was(owner, conn, work, run):
    set_level(owner, work, "standard")
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json={"body": note("Priors", "concept", ["Resulting", "Base rates"])})
    assert r.status_code == 201, r.text
    assert run_level(conn, run) == 0


def test_your_reading_above_the_agents_clearance_or_the_runs_ceiling_is_403_scope(app, owner, orchestrator, conn, work, run, reader_curator):
    """Its reading scope reads nothing there (ADR 0066), so it names no document either; nothing is written or raised."""
    set_level(owner, work, "standard")  # a write alone leaves the run at standard
    doc = article(conn, owner)
    body = {"body": note("Priors", "concept", ["Resulting", "Base rates"]), "from_reading": [{"document_id": doc}]}
    assert owner.patch(f"{UI}/levels", json={"reading": "private", "code": owner.code()}).status_code == 200  # above restricted
    r = run.put(f"{API}/vaults/{work}/notes/{NEW}", json=body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope", r.text
    assert run_level(conn, run) == 0
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    clear(owner, reader_curator, "private")
    task = goal(owner, title="File the article", assignee_id=reader_curator.id)
    assert owner.patch(f"{UI}/goals/{task['id']}", json={"ceiling": "restricted"}).status_code == 200
    under = run_as(app, owner, orchestrator, reader_curator)
    assert conn.execute("SELECT ceiling FROM agent_run WHERE id = ?", (under.run_id,)).fetchone()[0] == 1
    level = run_level(conn, under)
    r = under.put(f"{API}/vaults/{work}/notes/{NEW}", json=body)
    assert r.status_code == 403 and r.json()["error"]["code"] == "scope", r.text
    assert run_level(conn, under) == level and rows(conn) == [] and owner.get(f"{UI}/vaults/{work}/notes/{NEW}").status_code == 404


def test_a_stale_etag_or_a_create_where_a_note_is_records_nothing(owner, conn, work, run):
    doc = article(conn, owner)
    named = {"from_reading": [{"document_id": doc}]}
    r = run.put(f"{API}/vaults/{work}/notes/{RESULTING}", json={"body": note("Resulting", "concept", ["Priors"]), "etag": "0" * 40} | named)
    assert r.status_code == 412, r.text
    r = run.patch(f"{API}/vaults/{work}/notes/{RESULTING}", json={"edits": [{"old": "Judging a decision", "new": "Judging a call"}], "etag": "0" * 40} | named)
    assert r.status_code == 412, r.text
    r = run.put(f"{API}/vaults/{work}/notes/{RESULTING}", json={"body": note("Resulting", "concept", ["Priors"])} | named)
    assert r.status_code == 409, r.text
    assert rows(conn) == []


def test_a_rename_takes_no_from_reading(owner, conn, work):
    doc = article(conn, owner)
    r = owner.patch(f"{UI}/vaults/{work}/notes/{RESULTING}", json={"rename": "Knowledge/Concepts/Results.md", "from_reading": [{"document_id": doc}]})
    assert r.status_code == 422
    assert owner.get(f"{UI}/vaults/{work}/notes/{RESULTING}").status_code == 200 and rows(conn) == []


def test_the_note_tools_take_from_reading_and_it_reaches_the_route(owner, conn, work, run):
    doc = article(conn, owner)
    named = [{"document_id": doc}]
    failed, got = run.tool("write_note", vault_id=work, path=NEW, body=note("Priors", "concept", ["Resulting", "Base rates"]), from_reading=named)
    assert not failed, got
    failed, got = run.tool("append_note", vault_id=work, path="Knowledge/log.md", append="- filed", from_reading=named)
    assert not failed, got
    etag = run.get(f"{API}/vaults/{work}/notes/{RESULTING}").json()["etag"]
    failed, got = run.tool("edit_note", vault_id=work, path=RESULTING, etag=etag, edits=[{"old": "Judging a decision", "new": "Judging a call"}], from_reading=named)
    assert not failed, got
    assert [x["path"] for x in rows(conn)] == [NEW, "Knowledge/log.md", RESULTING]
    failed, got = run.tool("append_note", vault_id=work, path="Knowledge/log.md", append="- x", from_reading=[{"document_id": "z" * 24}])
    assert failed and got["error"]["code"] == "invalid"


# --- sources() across the ledger and note_reading ----------------------------------------------------------------------


def test_a_ledger_record_and_a_note_reading_row_of_one_document_are_one_source_by_the_latest(owner, conn, work, run):
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    first = highlight_of(owner, doc)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Write the base rate down first."}).status_code == 201
    second = next(h["id"] for h in owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"] if h["id"] != first)
    with db.write(conn):  # later than the ledger's report, as a write's record would be
        conn.execute(note_reading.INSERT, (work, RATES, doc, "An article on base rates", json.dumps([second]), None, None, None, "2999-01-01T00:00:00.000Z"))
    [source] = sources_of(owner, work, RATES)
    assert (source["document_id"], source["highlight"], source["at"]) == (doc, second, "2999-01-01T00:00:00.000Z")
    assert owner.delete(f"{R}/highlights/{second}").status_code == 204
    assert sources_of(owner, work, RATES)[0]["highlight"] == first  # the ledger's, still there


def test_a_note_reading_row_changes_nothing_the_ledgers_readers_say(owner, conn, work, run):
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    other = article(conn, owner, title="Never added to knowledge")
    until = {"before": datetime.now(UTC).replace(microsecond=0).isoformat()}  # the changelog's day, fixed

    def said() -> tuple:
        knowledge = {d["id"]: (d["knowledge"], d["knowledge_added"]) for d in owner.get(f"{R}/documents").json()["documents"]}
        return (knowledge, ingest.filed_from_reading(conn, "2000-01-01", "3000-01-01"), owner.get(f"{UI}/ingest/changelog", params=until).json(),
                owner.get(f"{UI}/ingest/review").json(), owner.get(f"{R}/documents/{doc}/knowledge").json(), owner.get(f"{R}/documents/{other}/knowledge").json(),
                owner.get(f"{R}/documents/{doc}/receipt").json())

    before = said()
    with db.write(conn):
        for path, d in ((RATES, doc), (RESULTING, other), (NEW, other)):
            conn.execute(note_reading.INSERT, (work, path, d, "x", "[]", None, None, None, goals.now_iso()))
    assert said() == before
    # Add to knowledge: a document with only a note_reading row is queued, never `done`
    r = owner.put(f"{R}/documents/{other}/knowledge", json={"reason": ""})
    assert r.status_code == 200 and r.json() == owner.get(f"{R}/documents/{other}/knowledge").json() and r.json() != before[5]


# --- the backfill ------------------------------------------------------------------------------------------------------


def cite(owner, work, path: str, fm_source: str | None, *items: str) -> None:
    fm = f"sources: [\"{fm_source}\"]\n" if fm_source else ""
    body = f"---\ntitle: {path}\ntype: concept\n{fm}---\nA made-up note.\n" + ("\n### Source\n" + "".join(f"- {i}\n" for i in items) if items else "")
    assert owner.put(f"{UI}/vaults/{work}/notes/{path}", json={"body": body}).status_code == 201


def test_the_backfill_lists_records_what_you_approve_never_twice_and_never_touches_the_ledger(app, owner, conn, work, run):
    _, filed = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)  # RATES has a ledger record of it
    revisited = reading.add_document(conn, NOW, title="On base rates, revisited", html=ARTICLE, author="A. Writer", site_name="example.org")
    primer = article(conn, owner, title="On base rates")
    twice = [article(conn, owner, title="Twice told tales"), article(conn, owner, title="Twice told tales")]
    cite(owner, work, "Knowledge/Concepts/A.md", "On base rates, revisited", "On base rates, revisited — A. Writer, saved 2026-05-02")
    cite(owner, work, "Knowledge/Concepts/B.md", None, "On base rates: a primer")
    cite(owner, work, "Knowledge/Concepts/C.md", None, "Twice told tales, A. Writer")
    cite(owner, work, "Knowledge/Concepts/D.md", None, "On base rates and priors")
    cite(owner, work, "Knowledge/Concepts/E.md", None, "On base rates")  # has a note_reading row of it already
    assert owner.patch(f"{UI}/vaults/{work}/notes/{RATES}", json={"append": "### Source\n- An article on base rates, saved 2026-11-09"}).status_code == 200
    with db.write(conn):
        conn.execute(note_reading.INSERT, (work, "Knowledge/Concepts/E.md", primer, "On base rates", "[]", None, None, None, goals.now_iso()))
    ledger = [tuple(r) for r in conn.execute("SELECT * FROM ingest ORDER BY id")]
    settings = app.state.settings

    found = note_reading.listing(conn, settings)
    assert [(p.path, p.document_id) for p in found.proposals] == [("Knowledge/Concepts/A.md", revisited), ("Knowledge/Concepts/B.md", primer)]
    assert [(p.path, sorted(p.others)) for p in found.ambiguous] == [("Knowledge/Concepts/C.md", sorted(twice))]
    printed: list[str] = []
    note_reading.show(found, printed.append)
    assert printed[:4] == ["Notes that cite a document in your library by its title:",  # cited twice: once, by the first
                           "  1. Work · Knowledge/Concepts/A.md\n     cites \"On base rates, revisited\"\n     → On base rates, revisited — A. Writer · example.org"
                           " (saved 2026-11-09, in the Inbox)",
                           "  2. Work · Knowledge/Concepts/B.md\n     cites \"On base rates: a primer\"\n     → On base rates (saved 2026-11-09, in the Inbox)",
                           "Ambiguous, never recorded: more than one document in your library has the title. Delete the duplicate in the Reader and run it again."]
    assert printed[-2:] == ["2 to record, 1 ambiguous", f"fingerprint {found.fingerprint}"]

    with pytest.raises(ValueError, match="changed since the list"):
        note_reading.record(conn, settings, "0" * 64, set())
    with pytest.raises(ValueError, match="no number 3"):
        note_reading.record(conn, settings, found.fingerprint, {3})
    assert len(rows(conn)) == 1
    said: list[str] = []
    assert note_reading.record(conn, settings, found.fingerprint, {2}, said.append) == 0
    assert said == ["recorded 1 link to your reading"]
    [_, made] = rows(conn)
    assert (made["path"], made["document_id"], made["title"], made["highlights_json"], made["agent_id"], made["run_id"], made["commit_sha"]) == (
        "Knowledge/Concepts/A.md", revisited, "On base rates, revisited", "[]", None, None, None)
    assert shortly(sources_of(owner, work, "Knowledge/Concepts/A.md")) == [("article", None, revisited, "On base rates, revisited", None, False)]

    again = note_reading.listing(conn, settings)
    assert [(p.path, p.document_id) for p in again.proposals] == [("Knowledge/Concepts/B.md", primer)]  # the one left out
    note_reading.record(conn, settings, again.fingerprint, set(), said.append)
    assert note_reading.listing(conn, settings).proposals == [] and len(rows(conn)) == 3
    assert [tuple(r) for r in conn.execute("SELECT * FROM ingest ORDER BY id")] == ledger and filed not in [r["document_id"] for r in rows(conn)]


def test_the_fingerprint_is_of_the_list_as_numbered():
    """--leave-out's numbers mean what they meant: the same links in another order (a vault renamed) are another list."""
    doc = {"remote_key": "doc:" + "a" * 24, "title": "T"}
    one, two = (note_reading.Proposal(1, "V", p, "c", doc) for p in ("a.md", "b.md"))
    assert note_reading.Listing([one, two], [], []).fingerprint != note_reading.Listing([two, one], [], []).fingerprint


def test_leave_out_without_record_is_an_error(app, settings, conn, work, capsys, monkeypatch):
    monkeypatch.setenv("LOAM_DB", settings.db_path)
    assert cli.main(["link-reading", "--leave-out", "3"]) == 1
    assert "--leave-out goes with --record: nothing was recorded" in capsys.readouterr().err and rows(conn) == []


def test_a_vault_not_synced_is_skipped_with_a_line(app, owner, conn, work):
    store.create_integration(conn, kind="vault", name="Later", permission="read_write", default_tags=[], config={"local": True}, secret_refs={})
    found = note_reading.listing(conn, app.state.settings)
    assert found.skipped == ["Later: skipped. This vault hasn't synced yet"] and found.proposals == []


def test_a_document_without_a_title_matches_nothing(app, owner, conn, work):
    reading.add_document(conn, datetime.now(UTC), title="", html="<p>Untitled.</p>")
    cite(owner, work, "Knowledge/Concepts/Blank.md", None, ", A. Writer", "(untitled)")
    assert note_reading.listing(conn, app.state.settings).proposals == []
