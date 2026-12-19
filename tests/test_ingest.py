"""The ingest (loam.ingest) and note lint (loam.lint): a job's sources, their link candidates, the ledger as the
cursor, finish_ingest checked against the run's audit, follow-ups into your Inbox, Needs you, and the lint rules on
invented notes. GitHub is a bare repository on disk (tests/fake_vault.py). Every note here is made up."""

import json
import subprocess
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from conftest import PUBLIC_URL, cleared
from fake_vault import REAL_GIT, VaultRemote
from test_integrations import sync
from test_mcp import Agent, bearer, run_as
from test_notes import connect
from loam import db, highlights, ingest, lint, notes, reading, secrets
from loam.http import ApiError
from loam.integrations import highlighted, store, vault

API, UI = "/api/v1", "/ui/api"
JOBS = f"{UI}/ingest/jobs"

RESULTING = "Knowledge/Concepts/Resulting.md"
ANA = "Knowledge/People/Ana Novak.md"
MONDAY, TUESDAY, READING = "Daily/2026-11-02.md", "Daily/2026-11-03.md", "Inputs/An article on base rates.md"


def note(title: str, kind: str, related: list[str], sources: list[str] | None = None, extra: str = "") -> str:
    """A note as the wiki's rules want it: frontmatter, a body, then Related to, Tags and (with sources) Source."""
    head = f"---\ntitle: {title}\ntype: {kind}\ncreated: 2026-09-01\nupdated: 2026-10-20\n" + (f"sources: [{', '.join(sources)}]\n" if sources else "") + "---\n"
    tail = "\n### Related to\n" + "".join(f"- [[{r}]]\n" for r in related) + "\n### Tags\n#example\n" + ("\n### Source\n- " + sources[0] + "\n" if sources else "")
    return head + f"# {title}\n{extra or 'A made-up note for the tests.'}\n" + tail


# An invented wiki: a knowledge folder with a type per folder and its hubs at the top, daily notes, an input, a
# private folder no agent may see.
WORK = {
    "Knowledge/index.md": "---\ntitle: Index\ntype: index\n---\n- [[Resulting]]\n- [[Ana Novak]]\n",
    "Knowledge/log.md": "# Log\n",
    RESULTING: note("Resulting", "concept", ["Base rates", "Decision journal"], ["A book about bets"], "Judging a decision by its outcome."),
    "Knowledge/Concepts/Base rates.md": note("Base rates", "concept", ["Resulting", "Decision journal"]),
    "Knowledge/Concepts/Opportunity cost.md": note("Opportunity cost", "concept", ["Resulting", "Base rates"]),
    "Knowledge/Mental Models/Decision journal.md": note("Decision journal", "mental-model", ["Resulting", "Base rates"]),
    ANA: note("Ana Novak", "person", ["Lin Park", "Pricing review"]).replace("type: person\n", "type: person\naliases: [A. Novak]\n"),
    "Knowledge/People/Lin Park.md": note("Lin Park", "person", ["Ana Novak", "Pricing review"]),
    "Knowledge/Projects/Pricing review.md": note("Pricing review", "project", ["Ana Novak", "Lin Park"]),
    MONDAY: "# Monday\nMet Ana about the pricing review. We talked about resulting: judging the call by how it turned out.\n"
            "- [ ] Send Ana the pricing memo\n- [ ] Draft the Q4 summary @analyst\n",
    TUESDAY: "# Tuesday\nQuiet day. Read about base rates.\n",
    READING: "---\ntitle: Base rates, an input\n---\nA saved article on base rates.\n",
    "Private/Ana.md": "---\ntitle: Ana\n---\nResulting, privately.\n",
    "Private/Resulting.md": "Private resulting.\n",
}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def remote(monkeypatch):
    return VaultRemote(monkeypatch, url="https://github.test/work-account/notes.git", notes=WORK)


@pytest.fixture
def work(owner, remote):
    return connect(owner, remote, name="Work", tags=("work",), hidden_paths=["Private/"], append_only_paths=["Knowledge/log.md"], lint_paths=["Knowledge/"])


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])


@pytest.fixture
def curator(app, owner, work) -> Agent:
    made = owner.post(f"{UI}/agents", json={"name": "curator", "scopes": ["write"], "vault_grants": [{"vault_id": work, "level": "write"}]})
    assert made.status_code == 201, made.text
    c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
    c.id = made.json()["id"]
    return c


def agent_id(owner, name="curator") -> int:
    return next(a["id"] for a in owner.get(f"{UI}/agents").json()["agents"] if a["name"] == name)


def job(owner, work, name="daily", patterns=("Daily/**", "Inputs/**"), **more) -> dict:
    """A job run by the curator, unless `agent_id` says another."""
    body = {"name": name, "agent_id": agent_id(owner), "sources": [{"vault_id": work, "patterns": list(patterns), "target_vault_id": work}]}
    r = owner.post(JOBS, json=body | more)
    assert r.status_code == 201, r.text
    return r.json()


def inputs(agent, name="daily") -> dict:
    r = agent.get(f"{API}/ingest/inputs", params={"job": name})
    assert r.status_code == 200, r.text
    return r.json()


def filed(path: str, sha: str, vault_id: int, **more) -> dict:
    return {"vault_id": vault_id, "path": path, "sha": sha, "outcome": "filed", **more}


# --- ingest_inputs -----------------------------------------------------------------------------------------------------


def test_the_same_data_gives_the_same_sources_in_the_same_order_oldest_first_capped(app, owner, remote, work, curator):
    """No clock is read: two calls over the same commits answer the same, byte for byte. The oldest change comes first,
    then vault and path; past the cap the rest wait, counted."""
    time.sleep(1.1)  # a later commit time than the first sync's
    remote.write("Daily/2026-11-01.md", "# Sunday\nWritten last, sorted first by name.\n")
    sync(app, work)
    job(owner, work, cap=3)
    first, second = inputs(curator), inputs(curator)
    assert first == second
    assert [s["path"] for s in first["sources"]] == [MONDAY, TUESDAY, READING] and first["pending"] == 4
    assert [s["path"] for s in inputs(curator)["sources"]] == [MONDAY, TUESDAY, READING]
    saved = owner.get(JOBS).json()["jobs"][0]
    assert owner.put(f"{JOBS}/{saved['id']}", json={k: saved[k] for k in ("name", "agent_id", "sources", "since")} | {"cap": 10}).status_code == 200
    assert inputs(curator)["sources"][-1]["path"] == "Daily/2026-11-01.md"


def test_a_source_comes_whole_with_its_scope_and_nothing_hidden_is_ever_one(owner, work, curator):
    """The text is the note's, every line of it (dispatch's `@agent` lines too: an earlier change acts on them, the curator only
    reads); a pattern that covers the whole vault still serves nothing under a hidden path."""
    job(owner, work)
    monday = inputs(curator)["sources"][0]
    assert monday["text"] == WORK[MONDAY] and monday["frontmatter"] == {} and monday["truncated"] is False
    assert (monday["vault_id"], monday["scope"], monday["target_vault_id"], len(monday["sha"])) == (work, ["work"], work, 40)
    reading = next(s for s in inputs(curator)["sources"] if s["path"] == READING)
    assert reading["title"] == "Base rates, an input" and reading["text"] == "A saved article on base rates.\n"
    job(owner, work, name="all", patterns=("**",))
    every = [s["path"] for s in inputs(curator, "all")["sources"]]
    assert MONDAY in every and RESULTING in every and not [p for p in every if p.startswith("Private/")]


def test_link_candidates_are_the_target_vaults_notes_the_text_names_never_a_hidden_one(owner, work, curator):
    """Monday mentions "resulting" (stemmed: the title is "Resulting") and "Ana" (a person's first name), "the pricing
    review" (a title) and "base" alone, which names nothing; Private/ has an "Ana" and a "Resulting" too."""
    job(owner, work)
    found = {c["path"]: c for c in inputs(curator)["sources"][0]["candidates"]}
    assert set(found) == {RESULTING, ANA, "Knowledge/Projects/Pricing review.md"}
    assert (found[ANA]["matched"], found[ANA]["type"], found[RESULTING]["matched"]) == ("Ana", "person", "Resulting")
    reading = next(s for s in inputs(curator)["sources"] if s["path"] == READING)
    assert [c["path"] for c in reading["candidates"]] == ["Knowledge/Concepts/Base rates.md"]


def test_candidates_stem_words_and_match_aliases_as_whole_words():
    targets = {"A.md": {"title": "Resulting", "aliases": [], "type": "concept"},
               "B.md": {"title": "Ana Novak", "aliases": ["A. Novak"], "type": "person"},
               "C.md": {"title": "Decision journal", "aliases": [], "type": "mental-model"},
               "D.md": {"title": "Ana", "aliases": [], "type": None},
               "E.md": {"title": "Lin Park", "aliases": [], "type": "People"}}  # `people`, as some wikis type them, is a person too
    assert [c["path"] for c in ingest.candidates("The results were in; Mr A. Novak agreed.", targets)] == ["A.md", "B.md"]
    assert [c["path"] for c in ingest.candidates("Decision journals and a banana", targets)] == ["C.md"]
    assert [c["path"] for c in ingest.candidates("Ana", targets, skip="D.md")] == ["B.md"]
    long = {"3.md": {"title": "Theory of constraints", "aliases": [], "type": None},
            "8.md": {"title": "one two three four five six seven eight", "aliases": [], "type": None},  # NAME_WORDS: the longest that matches
            "9.md": {"title": "alpha bravo charlie delta echo foxtrot golf hotel india", "aliases": [], "type": None}}
    text = "On the theory of constraints; one two three four five six seven eight; alpha bravo charlie delta echo foxtrot golf hotel india."
    assert [c["path"] for c in ingest.candidates(text, long)] == ["3.md", "8.md"]
    assert [(c["path"], c["matched"]) for c in ingest.candidates("Lunch with Lin, then Ana Novak.", targets)] == [
        ("B.md", "Ana Novak"), ("D.md", "Ana"), ("E.md", "Lin")]  # a title before a first name


def test_hidden_or_ungranted_vaults_are_404_and_the_job_needs_the_notes_scope(app, owner, work, curator):
    job(owner, work)
    plain = bearer(app, owner.post(f"{UI}/agents/{owner.post(f'{UI}/agents', json={'name': 'plain', 'scopes': ['write']}).json()['id']}/tokens").json()["token"])
    assert plain.get(f"{API}/ingest/inputs", params={"job": "daily"}).json()["error"]["code"] == "scope"
    assert curator.get(f"{API}/ingest/inputs", params={"job": "nope"}).status_code == 404
    for path in ("/ingest/jobs", "/ingest/review"):
        assert curator.get(f"{API}{path}").status_code == 404  # yours alone: /ui/api only


def test_a_backlog_over_the_budget_drains_a_batch_a_call_and_a_source_too_large_alone_comes_alone_in_pages(app, owner, orchestrator, remote, work, curator,
                                                                                                         monkeypatch):
    """Each batch holds as many sources as fit the budget, oldest first, and stops at the first that doesn't: the
    rest come once those are reported, in the same run, none skipped or twice. A note too large to send even alone, in
    the middle of the backlog, is a batch of its own, its text left for get_note, whose pages at the source's sha are the
    note exactly."""
    long = "Inputs/Input 3, a long read.md"  # after Input 2 by its commit and by its path
    for n in range(8):
        if n == 3:
            remote.write(long, "---\ntitle: A long read\n---\n" + "A made-up line of a long read, about base rates. " * 200)
        remote.write(f"Inputs/Input {n}.md", f"# Input {n}\n" + "A made-up line about resulting and base rates. " * 20)
    sync(app, work)
    made = job(owner, work, cap=50)
    run = run_as(app, owner, orchestrator, curator)
    order = [s["path"] for s in inputs(run)["sources"]]  # all of them in one batch, at the budget as it is
    assert len(order) == 12 and order.index("Inputs/Input 2.md") < order.index(long) < order.index("Inputs/Input 3.md")
    monkeypatch.setattr(ingest, "ANSWER_MAX", 3_000)
    monkeypatch.setattr(notes, "ANSWER_MAX", 3_000)  # get_note's pages too
    served, calls = [], 0
    while (got := run.get(f"{API}/ingest/inputs", params={"job": "daily"})).json()["sources"]:
        batch, calls = got.json()["sources"], calls + 1
        assert len(got.content) <= 3_000 and got.json()["pending"] == len(order) - len(served)
        for s in (s for s in batch if s["paged"]):
            assert len(batch) == 1 and s["text"] is None and s["path"] == long
            body, offset = [], 0
            while offset is not None:
                page = run.get(f"{API}/vaults/{work}/notes/{long}", params={"offset": offset}).json()
                assert page["etag"] == s["sha"]
                body, offset = body + [page["body"]], page["next_offset"]
            assert "".join(body) == remote.read(long) and s["length"] == len(remote.read(long)) and len(body) > 1
        assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(s["path"], s["sha"], work, outcome="skipped") for s in batch]}).status_code == 200
        served += [s["path"] for s in batch]
    assert served == order and calls >= 5


def test_a_run_reads_on_up_to_its_cap_and_the_same_batch_again_until_it_reports(app, owner, orchestrator, remote, work, curator, monkeypatch):
    """The cap is a run's. Asked again before it reports, a run gets the same batch; once it reported, the next
    ones, up to the cap in all; then nothing, while the rest wait for the next run."""
    for n in range(6):
        remote.write(f"Inputs/Input {n}.md", f"# Input {n}\n" + "A made-up line about resulting and base rates. " * 20)
    sync(app, work)
    made = job(owner, work, cap=5)
    monkeypatch.setattr(ingest, "ANSWER_MAX", 3_000)  # two or three a batch
    run = run_as(app, owner, orchestrator, curator)
    first = inputs(run)
    assert inputs(run) == first and len(first["sources"]) < 5  # nothing reported: the same batch
    served = []
    while batch := inputs(run)["sources"]:
        assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(s["path"], s["sha"], work, outcome="skipped") for s in batch]}).status_code == 200
        served += [s["path"] for s in batch]
    assert len(served) == 5 == len(set(served)) and inputs(run)["pending"] == 9 - 5
    assert inputs(curator)["sources"][0]["path"] not in served  # outside this run (the next one): the next ones


def test_a_source_too_large_to_send_even_in_pages_comes_by_what_names_it_and_its_review_lets_the_next_come(app, owner, orchestrator, remote, work, curator):
    """A 39 KB frontmatter would fit one page of get_note, but leave its body about a hundred characters a page:
    alone, `truncated`, with its title. Reported for review, the source behind it comes next."""
    big, later = "Inputs/Big frontmatter.md", "Inputs/Later.md"
    remote.write(big, "---\ntitle: Big\nsummary: " + "x" * 39_000 + "\n---\n" + "A made-up line. " * 800)
    remote.write(later, "# Later\nA made-up note behind it.\n")
    sync(app, work)
    made = job(owner, work, patterns=(big, later))
    run = run_as(app, owner, orchestrator, curator)
    [source] = inputs(run)["sources"]
    assert source == {"kind": "note", "vault_id": work, "path": big, "sha": source["sha"], "updated": source["updated"], "target_vault_id": work,
                      "title": "Big", "text": "", "truncated": True, "paged": False}
    review = filed(big, source["sha"], work, outcome="review", reason="too large to read")
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [review]}).status_code == 200
    assert [s["path"] for s in inputs(run)["sources"]] == [later]


def test_a_note_longer_than_a_run_can_read_comes_truncated_not_paged(app, owner, remote, work, curator):
    """PAGED_MAX: a plain note of 410,000 characters, under NOTE_MAX, would be a dozen pages and more: review."""
    long = "Inputs/Very long.md"
    remote.write(long, "# Very long\n" + "A made-up line of a very long note. " * 11_400)
    sync(app, work)
    job(owner, work, patterns=(long,))
    [source] = inputs(curator)["sources"]
    assert len(remote.read(long)) > ingest.PAGED_MAX and (source["truncated"], source["paged"], source["title"]) == (True, False, "Very long")


def test_candidates_are_the_first_50_by_title_then_alias_then_first_name_with_their_total(owner, work, curator):
    targets = {f"N{i:03}.md": {"title": f"Topic {i:03}", "aliases": [], "type": None} for i in range(60)} | {
        "A.md": {"title": "Ana Novak", "aliases": ["The analyst"], "type": "person"}, "B.md": {"title": "Bo Lind", "aliases": [], "type": "person"}}
    found = ingest.candidates("Bo met the analyst. " + " ".join(f"Topic {i:03}." for i in reversed(range(60))), targets)
    assert [c["path"] for c in found] == [f"N{i:03}.md" for i in range(60)] + ["A.md", "B.md"]  # titles, an alias, a first name
    job(owner, work)
    monday = inputs(curator)["sources"][0]
    assert monday["candidates_total"] == len(monday["candidates"]) == 3 and ingest.CANDIDATES_SHOWN == 50


# --- finish_ingest and the ledger --------------------------------------------------------------------------------------


def test_a_filed_source_is_gone_from_the_next_run_and_back_with_its_new_sha_once_edited(app, owner, orchestrator, remote, work, curator):
    made = job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    monday = inputs(run)["sources"][0]
    wrote = run.put(f"{API}/vaults/{work}/notes/Knowledge/Concepts/Pricing.md", json={"body": note("Pricing", "concept", ["Resulting", "Base rates"])})
    assert wrote.status_code == 201 and wrote.json()["lint"] == []
    done = run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": "Knowledge/Concepts/Pricing.md"}])]})
    assert done.status_code == 200, done.text
    row = done.json()["ledger"][0]
    assert (row["outcome"], row["run_id"], row["notes"][0]["commit"]) == ("filed", run.run_id, remote.log("-1", "--format=%H").strip())
    assert MONDAY not in [s["path"] for s in inputs(run)["sources"]]
    remote.write(MONDAY, WORK[MONDAY] + "- [ ] Book the room\n")  # edited in Obsidian
    sync(app, work)
    again = next(s for s in inputs(curator)["sources"] if s["path"] == MONDAY)
    assert again["sha"] != monday["sha"] and again["text"].endswith("Book the room\n")


def test_finish_refuses_a_note_the_run_didnt_commit_and_is_idempotent(app, owner, orchestrator, work, curator, conn):
    made = job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    monday = inputs(run)["sources"][0]
    url = f"{API}/ingest/{made['id']}"
    tuesday = next(s for s in inputs(run)["sources"] if s["path"] == TUESDAY)
    for body in ([filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RESULTING}])],  # there, but not this run's
                 [filed(RESULTING, "a" * 40, work)],  # not a source of the job
                 [filed("Daily/2026-11-09.md", "a" * 40, work)],  # one of its patterns, but no such note
                 [{**filed(MONDAY, monday["sha"], work), "outcome": "review"}]):  # a review without its reason
        refused = run.post(url, json={"sources": [filed(TUESDAY, tuesday["sha"], work), *body]})
        assert refused.status_code == 422, (body, refused.text)
    every = job(owner, work, name="every", patterns=("**",))  # a pattern that takes in the hidden folder: only the index refuses it
    hidden = run.post(f"{API}/ingest/{every['id']}", json={"sources": [filed("Private/Ana.md", "a" * 40, work)]})
    assert hidden.status_code == 422 and "no such source" in hidden.json()["error"]["message"]
    assert curator.post(url, json={"sources": [filed(MONDAY, monday["sha"], work)]}).json()["error"]["code"] == "run_only"
    assert conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 0  # all or nothing
    report = {"sources": [filed(MONDAY, monday["sha"], work), {**filed(TUESDAY, tuesday["sha"], work), "outcome": "skipped"}]}
    first = run.post(url, json=report)
    assert first.status_code == 200 and run.post(url, json=report).json() == first.json()
    assert [(r["path"], r["outcome"]) for r in first.json()["ledger"]] == [(MONDAY, "filed"), (TUESDAY, "skipped")]
    assert conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 2


def test_a_note_another_run_wrote_isnt_this_runs(app, owner, orchestrator, work, curator, conn):
    """Run A writes a note and ends; run B, the same agent's, names it as its own: 422, nothing kept."""
    made = job(owner, work)
    first = run_as(app, owner, orchestrator, curator)
    monday = inputs(first)["sources"][0]
    path = "Knowledge/Concepts/Pricing.md"
    assert first.put(f"{API}/vaults/{work}/notes/{path}", json={"body": note("Pricing", "concept", ["Resulting", "Base rates"])}).status_code == 201
    assert first.post(f"{API}/runs/{first.run_id}/end", json={"status": "ok"}).status_code == 200
    second = run_as(app, owner, orchestrator, curator)
    refused = second.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": path}])]})
    assert refused.status_code == 422 and "this run made no commit" in refused.json()["error"]["message"]
    assert conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 0


def test_a_job_is_its_agents_alone(app, owner, orchestrator, work, curator):
    """Another agent that reads the same vault can neither read the job's sources nor report on them."""
    made = job(owner, work)
    other = owner.post(f"{UI}/agents", json={"name": "other", "scopes": ["write"], "vault_grants": [{"vault_id": work, "level": "read"}]}).json()
    reader = bearer(app, owner.post(f"{UI}/agents/{other['id']}/tokens").json()["token"])
    reader.id = other["id"]
    assert reader.get(f"{API}/vaults/{work}/notes").status_code == 200  # its grant is fine
    assert reader.get(f"{API}/ingest/inputs", params={"job": "daily"}).status_code == 404
    monday = inputs(curator)["sources"][0]
    run = run_as(app, owner, orchestrator, reader)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work)]}).status_code == 404
    assert owner.post(JOBS, json={"name": "nobody", "agent_id": 999, "sources": made["sources"]}).status_code == 422


def test_a_run_that_ends_without_reporting_leaves_its_sources_pending(app, owner, orchestrator, work, curator, conn):
    job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    before = inputs(run)
    assert run.put(f"{API}/vaults/{work}/notes/Knowledge/Concepts/Half.md", json={"body": note("Half", "concept", ["Resulting", "Base rates"])}).status_code == 201
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "failed", "summary": "crashed"}).status_code in (200, 204)
    assert inputs(curator)["sources"] == before["sources"] and conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 0


# --- follow-ups and Needs you ------------------------------------------------------------------------------------------


def test_follow_ups_are_inbox_entries_once_per_source_and_title_linked_to_the_note(app, owner, orchestrator, remote, work, curator):
    made = job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    monday = inputs(run)["sources"][0]
    report = {"sources": [filed(MONDAY, monday["sha"], work, followups=[
        {"title": "Send Ana the pricing memo", "horizon": "week"}, {"title": "Book the room", "horizon": "2026-11-12"}, {"title": "Think it over"}])]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    entries = owner.get(f"{UI}/unplanned").json()["entries"]
    link = f"{PUBLIC_URL}/#/knowledge/{work}/n/Daily%2F2026-11-02.md"
    assert sorted((e["source"], e["title"], e["horizon"], e["tags"], e["link"]) for e in entries) == [
        ("notes", "Book the room (2026-11-12)", "day", ["work"], link), ("notes", "Send Ana the pricing memo", "week", ["work"], link),
        ("notes", "Think it over", None, ["work"], link)]
    memo = next(e for e in entries if e["title"].startswith("Send"))
    assert owner.post(f"{UI}/unplanned/{memo['id']}/dismiss").status_code == 200
    # Edited, filed again by another run, which words a follow-up its own way: no second entry, and the dismissed one stays so.
    remote.write(MONDAY, WORK[MONDAY] + "More.\n")
    sync(app, work)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "ok"}).status_code in (200, 204)
    second = run_as(app, owner, orchestrator, curator)
    again = next(s for s in inputs(second)["sources"] if s["path"] == MONDAY)
    report = {"sources": [filed(MONDAY, again["sha"], work, followups=[{"title": "send ana the  pricing memo"}, {"title": "Think it over"}])]}
    assert second.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert len(owner.get(f"{UI}/unplanned").json()["entries"]) == 2
    assert [e["id"] for e in owner.get(f"{UI}/unplanned", params={"state": "dismissed"}).json()["entries"]] == [memo["id"]]


PRICING, GARDEN, BOTH, UNTAGGED = (f"Transcripts/2026-11-0{n} {t}.md" for n, t in ((2, "Pricing"), (3, "Garden"), (4, "Both"), (5, "Untagged")))


def test_a_meetings_scope_is_its_own_tags_in_a_vault_without_one(app, owner, orchestrator, monkeypatch, remote, work, curator):
    """Meetings has no tag: a meeting's scope is its own tags, and it's filed in the one vault whose tag is among them
    (Home's #personal, the work vault's #work); tagged both, or neither, in the job's target: Home, the private personal
    vault, as the owner's is Personal. Home's id is higher than the work vault's, so "the first that matches" would fail here."""
    home_remote = VaultRemote(monkeypatch, url="https://github.test/owner/home.git", env="TEST_HOME_TOKEN", alongside=remote,
                              notes={"Garden/Composting.md": "---\ntitle: Composting\ntype: concept\n---\nLeaves and time.\n"})
    home = connect(owner, home_remote, name="Home", tags=("personal",), lint_paths=["Garden/"])  # else held
    meeting = "---\ntype: meeting\ntags: [{}]\n---\n{}\n"
    meetings_remote = VaultRemote(monkeypatch, url="https://github.test/owner/meetings.git", env="TEST_MEETINGS_TOKEN", alongside=remote, notes={
        PRICING: meeting.format("work, pricing, 15", "# Pricing\nAna: resulting."), GARDEN: meeting.format("personal", "# Garden\nComposting with Ana, resulting in soil."),
        BOTH: meeting.format("work, personal", "# Both\nResulting, composting."), UNTAGGED: meeting.format("", "# Untagged\nResulting, composting.")})
    meetings = connect(owner, meetings_remote, name="Meetings", tags=())
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": meetings, "level": "read"}]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [*grants, {"vault_id": home, "level": "read"}]}).status_code == 200
    made = job(owner, meetings, name="meetings", patterns=("Transcripts/**",), sources=[{"vault_id": meetings, "patterns": ["Transcripts/**"], "target_vault_id": home}])
    run = run_as(app, owner, orchestrator, curator)
    got = {s["path"]: s for s in inputs(run, "meetings")["sources"]}
    filed_in = {p: (s["scope"], s["target_vault_id"], {c["path"] for c in s["candidates"]}) for p, s in got.items()}
    assert filed_in == {
        PRICING: (["work", "pricing"], work, {RESULTING, ANA}),  # 15 is no tag loam can hold
        GARDEN: (["personal"], home, {"Garden/Composting.md"}),  # filed in Home, its candidates Home's: no work note
        BOTH: (["work", "personal"], home, {"Garden/Composting.md"}),  # two vaults match: the job's target
        UNTAGGED: ([], home, {"Garden/Composting.md"})}  # none: the job's target
    # A meeting routed to a vault the curator has no grant on is a 404, never filed somewhere else quietly.
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [grants[1], {"vault_id": home, "level": "read"}]}).status_code == 200
    refused = run.get(f"{API}/ingest/inputs", params={"job": "meetings"})
    assert refused.status_code == 404 and PRICING in refused.json()["error"]["message"]
    assert "a vault you can't read" in refused.json()["error"]["message"]  # which meeting, and why: for the report to Assistant
    report = {"sources": [filed(PRICING, got[PRICING]["sha"], meetings, followups=[{"title": "Call Ana back"}])]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert owner.get(f"{UI}/unplanned").json()["entries"][0]["tags"] == ["work", "pricing"]


# --- held: a target vault without lint paths ---


def home_vault(owner, monkeypatch, remote, notes: dict[str, str], **config) -> tuple[int, VaultRemote]:
    """A second vault, Home (#personal), with no lint paths unless `config` says so."""
    home_remote = VaultRemote(monkeypatch, url="https://github.test/owner/home.git", env="TEST_HOME_TOKEN", alongside=remote, notes=notes)
    return connect(owner, home_remote, name="Home", tags=("personal",), **config), home_remote


def test_a_vault_without_lint_paths_holds_its_own_sources_never_the_others_and_they_come_in_order_once_set(
        app, owner, orchestrator, monkeypatch, remote, work, curator):
    """The curator writes only inside a target vault's lint paths, so a source filed in a vault with none is held:
    counted by vault, never served, and the job's other sources fill the batch to the run's cap. Its place is kept: once
    the vault has a lint path the agent can see (as list_vaults says; a hidden one is none), its sources come, oldest
    first."""
    home, home_remote = home_vault(owner, monkeypatch, remote, {f"Inputs/Home {n}.md": f"# Home {n}\nA made-up line about composting.\n" for n in range(3)})
    time.sleep(1.1)  # the work vault's sources change after Home's, so Home's are the oldest: before an earlier change they filled every batch
    for n in range(3):
        remote.write(f"Later/Work {n}.md", f"# Work {n}\nA made-up line about resulting.\n")
    sync(app, work)
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": grants}).status_code == 200
    made = job(owner, work, cap=2, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home},
                                             {"vault_id": work, "patterns": ["Later/**"], "target_vault_id": work}])
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run)
    assert [s["path"] for s in got["sources"]] == ["Later/Work 0.md", "Later/Work 1.md"]  # to the cap, none of Home's
    assert got["pending"] == 3 and got["held"] == [{"vault_id": home, "name": "Home", "sources": 3, "reason": ingest.NO_LINT_PATHS}]  # disjoint: 6 wait in all
    report = {"sources": [filed(s["path"], s["sha"], work, outcome="skipped") for s in got["sources"]]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert inputs(run)["sources"] == [] and inputs(run)["held"][0]["sources"] == 3  # the run's cap: a held source takes no place
    hidden_only = home_remote.body["config"] | {"hidden_paths": ["Private/"], "lint_paths": ["Private/Notes/"]}
    assert owner.patch(f"{UI}/integrations/{home}", json={"code": owner.code(), "config": hidden_only}).status_code == 200
    assert curator.get(f"{API}/vaults").json()["vaults"][0]["lint_paths"] == [] and inputs(curator)["held"][0]["sources"] == 3
    assert owner.patch(f"{UI}/integrations/{home}", json={"code": owner.code(), "config": home_remote.body["config"] | {"lint_paths": ["Knowledge/"]}}).status_code == 200
    released = inputs(curator)  # the next run's batch: Home's, oldest first, ahead of the work vault's last
    assert [s["path"] for s in released["sources"]] == ["Inputs/Home 0.md", "Inputs/Home 1.md"]
    assert released["pending"] == 4 and released["held"] == []


def test_lint_paths_set_during_a_run_release_its_held_sources_within_what_is_left_of_its_cap(app, owner, orchestrator, monkeypatch, remote, work,
                                                                                             curator):
    """A run that used part of its cap, then asks again once Home's lint paths are set, gets Home's held sources in
    the same run, oldest first, up to what's left of its cap, and then nothing."""
    home, home_remote = home_vault(owner, monkeypatch, remote, {f"Inputs/Home {n}.md": f"# Home {n}\nA made-up line about composting.\n" for n in range(3)})
    time.sleep(1.1)  # Home's are the oldest
    remote.write("Later/Work 0.md", "# Work 0\nA made-up line about resulting.\n")
    sync(app, work)
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": grants}).status_code == 200
    made = job(owner, work, cap=3, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home},
                                             {"vault_id": work, "patterns": ["Later/**"], "target_vault_id": work}])
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run)
    assert [s["path"] for s in got["sources"]] == ["Later/Work 0.md"] and got["held"][0]["sources"] == 3
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed("Later/Work 0.md", got["sources"][0]["sha"], work, outcome="skipped")]}).status_code == 200
    assert owner.patch(f"{UI}/integrations/{home}", json={"code": owner.code(), "config": home_remote.body["config"] | {"lint_paths": ["Knowledge/"]}}).status_code == 200
    released = inputs(run)  # 1 of the cap's 3 used: 2 left
    assert [s["path"] for s in released["sources"]] == ["Inputs/Home 0.md", "Inputs/Home 1.md"] and released["held"] == [] and released["pending"] == 3
    report = {"sources": [filed(s["path"], s["sha"], home, outcome="skipped") for s in released["sources"]]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert inputs(run)["sources"] == [] and inputs(curator)["sources"][0]["path"] == "Inputs/Home 2.md"  # the cap: the rest next run


def test_lint_paths_removed_after_a_run_was_served_a_source_its_report_is_accepted_and_the_rest_are_held(app, owner, orchestrator, monkeypatch, remote,
                                                                                                        work, curator):
    """An earlier issue decides at each call: a run served Home's sources while it had lint paths may still report one after they're
    removed (finish_ingest doesn't ask), and the next call holds the rest."""
    home, home_remote = home_vault(owner, monkeypatch, remote, {f"Inputs/Home {n}.md": f"# Home {n}\nA made-up line about composting.\n" for n in range(3)},
                                   lint_paths=["Knowledge/"])
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": home, "level": "write"}]}).status_code == 200
    made = job(owner, home, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home}])
    run = run_as(app, owner, orchestrator, curator)
    served = inputs(run)["sources"]
    assert [s["path"] for s in served] == [f"Inputs/Home {n}.md" for n in range(3)]
    assert owner.patch(f"{UI}/integrations/{home}", json={"code": owner.code(), "config": home_remote.body["config"]}).status_code == 200  # no lint paths now
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(served[0]["path"], served[0]["sha"], home, outcome="skipped")]}).status_code == 200
    after = inputs(run)
    assert after["sources"] == [] and after["pending"] == 0 and after["held"] == [{"vault_id": home, "name": "Home", "sources": 2, "reason": ingest.NO_LINT_PATHS}]


def test_held_counts_a_vaults_notes_and_articles_together_and_a_held_article_isnt_taken(app, owner, orchestrator, monkeypatch, conn, remote, work,
                                                                                        reader_curator):
    """Held counts every source waiting for one vault's lint paths, notes and the Reader's articles alike, and only
    those: the notes filed in the work vault come. A held article isn't served, so its run doesn't take it: Undo works."""
    home, _ = home_vault(owner, monkeypatch, remote, {"Garden/Soil.md": "# Soil\n"})
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}]
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"vault_grants": grants}).status_code == 200
    job(owner, work, reader_vault_id=home, sources=[{"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": home},
                                                     {"vault_id": work, "patterns": ["Inputs/**"], "target_vault_id": work}])
    docs = [article(conn, owner), article(conn, owner, title="Later")]
    for doc in docs:
        add(owner, doc)
    got = inputs(run_as(app, owner, orchestrator, reader_curator))
    assert [s["path"] for s in got["sources"]] == [READING] and got["pending"] == 1
    assert got["held"] == [{"vault_id": home, "name": "Home", "sources": 4, "reason": ingest.NO_LINT_PATHS}]  # Monday, Tuesday and the two articles
    assert owner.delete(f"{R}/documents/{docs[0]}/knowledge").json()["state"] == "none"  # never taken by the run


def test_a_target_vault_the_agent_cant_read_is_never_held_nor_named_its_source_is_the_404_it_was(app, owner, monkeypatch, remote, work, curator):
    """An earlier change follows the ingest's rule for a vault the agent can't see: never named. A source filed in a vault the agent
    has no grant on isn't held (that would say the vault has no lint paths): it's served in its place, and when the
    batch reaches it, the 404 names the source, as before."""
    secret, _ = home_vault(owner, monkeypatch, remote, {"Garden/Soil.md": "# Soil\n"})  # no grant, no lint paths
    sources = [{"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}, {"vault_id": work, "patterns": ["Inputs/**"], "target_vault_id": secret}]
    job(owner, work, cap=2, sources=sources)
    job(owner, work, name="all", cap=3, sources=sources)
    got = curator.get(f"{API}/ingest/inputs", params={"job": "daily"})
    assert [s["path"] for s in got.json()["sources"]] == [MONDAY, TUESDAY] and got.json()["held"] == [] and "Home" not in got.text
    refused = curator.get(f"{API}/ingest/inputs", params={"job": "all"})
    assert refused.status_code == 404 and READING in refused.json()["error"]["message"] and "Home" not in refused.text


def test_a_review_waits_for_you_until_you_file_or_dismiss_it(app, owner, orchestrator, work, curator):
    made = job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    tuesday = next(s for s in inputs(run)["sources"] if s["path"] == TUESDAY)
    reported = {"sources": [{**filed(TUESDAY, tuesday["sha"], work), "outcome": "review", "reason": "Work or personal? It reads like both."}]}
    assert run.post(f"{API}/ingest/{made['id']}", json=reported).status_code == 200
    waiting = owner.get(f"{UI}/ingest/review").json()["review"]
    assert [(w["path"], w["reason"], w["job"], w["agent"], w["vault_id"]) for w in waiting] == [
        (TUESDAY, "Work or personal? It reads like both.", "daily", "curator", work)]
    assert TUESDAY not in [s["path"] for s in inputs(run)["sources"]]  # in the ledger: not offered to the curator again
    done = owner.post(f"{UI}/ingest/review/{waiting[0]['id']}", json={"outcome": "dismissed", "kind": "source"})
    assert done.status_code == 200 and done.json()["outcome"] == "dismissed" and done.json()["resolved_at"]
    assert owner.post(f"{UI}/ingest/review/{waiting[0]['id']}", json={"outcome": "filed", "kind": "source"}).status_code == 409
    assert owner.get(f"{UI}/ingest/review").json()["review"] == []
    assert run.post(f"{API}/ingest/{made['id']}", json=reported).json()["ledger"][0]["outcome"] == "dismissed"  # a repeat changes nothing


def test_jobs_are_yours_named_once_with_vaults_that_exist(owner, work, curator):
    made = job(owner, work, since="2026-11-01")
    assert (made["name"], made["agent_id"], made["cap"], made["since"], made["sources"][0]["patterns"]) == (
        "daily", curator.id, 10, "2026-11-01", ["Daily/**", "Inputs/**"])
    body = {"name": "daily", "agent_id": curator.id, "sources": [{"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}]}
    assert owner.post(JOBS, json=body).status_code == 409
    for bad in ({**body, "name": "Daily notes"}, {**body, "sources": []}, {**body, "cap": 0},
                {**body, "sources": [{"vault_id": 999, "patterns": ["x"], "target_vault_id": work}]},
                {**body, "sources": [{"vault_id": work, "patterns": ["../x"], "target_vault_id": work}]}):
        assert owner.post(JOBS, json={**bad, "name": bad["name"] if bad["name"] != "daily" else "other"}).status_code == 422, bad
    assert owner.delete(f"{JOBS}/{made['id']}").status_code == 204 and owner.get(JOBS).json()["jobs"] == []
    assert job(owner, work)["id"] > made["id"]  # a new id, never the old one


def test_since_leaves_out_notes_last_changed_before_it(owner, work, curator):
    job(owner, work, since="2999-01-01")
    assert inputs(curator) == {"job": inputs(curator)["job"], "pending": 0, "sources": [], "held": []}


# --- lint --------------------------------------------------------------------------------------------------------------


def index(notes: dict[str, str]) -> dict[str, dict]:
    """The vault's notes as an agent sees them: never the hidden ones (Private/ has its own Resulting and Ana)."""
    return {p: {"path": p, "type": vault.frontmatter(t)[0].get("type")} for p, t in notes.items() if not p.startswith("Private/")}


LINTED = {p: t for p, t in WORK.items() if lint.prefix(p, ["Knowledge/"])}


def test_the_invented_wikis_notes_pass_as_they_are_and_its_hubs_arent_linted():
    assert sorted(LINTED) == sorted(p for p in WORK if p.startswith("Knowledge/") and p.count("/") > 1)
    for path, text in LINTED.items():
        assert lint.problems(path, text, index(WORK), ["Knowledge/"]) == [], path
    assert lint.problems("Knowledge/Concepts/Base rates.md", WORK["Knowledge/Concepts/Base rates.md"], index(WORK) | {"Private/Resulting.md": {"path": "Private/Resulting.md", "type": None}}, ["Knowledge/"])[0][
        "rule"] == "related"  # two notes named Resulting: the link resolves to neither, as in Obsidian


GOOD = note("Sunk cost", "concept", ["Resulting", "Opportunity cost"], ["A book about bets"])


@pytest.mark.parametrize("rule, text, path", [
    ("frontmatter", GOOD.split("---\n", 2)[2], None),
    ("frontmatter", GOOD.replace("title: Sunk cost", "title: [unclosed"), None),
    ("title", GOOD.replace("title: Sunk cost\n", ""), None),
    ("type", GOOD.replace("type: concept\n", ""), None),
    ("type", GOOD.replace("type: concept", "type: concpet"), None),
    ("folder", GOOD, "Knowledge/People/Sunk cost.md"),
    ("dates", GOOD.replace("created: 2026-09-01\n", ""), None),
    ("dates", GOOD.replace("updated: 2026-10-20", "updated: last week"), None),
    ("sources", GOOD.replace("sources: [A book about bets]", "sources: A book about bets"), None),
    ("related", GOOD.split("### Related to")[0] + "### Tags\n#example\n\n### Source\n- x\n", None),
    ("related", GOOD.replace("- [[Opportunity cost]]", "- [[No such note]]"), None),
    ("related", GOOD.replace("- [[Opportunity cost]]", "- [[Ana]]"), None),  # Private/Ana.md isn't the caller's to see
    ("tags", GOOD.replace("### Tags", "### Labels"), None),
    ("source", GOOD.replace("### Source", "### Notes"), None),
])
def test_each_rule_is_flagged_on_its_own(rule, text, path):
    found = [p["rule"] for p in lint.problems(path or "Knowledge/Concepts/Sunk cost.md", text, index(WORK), ["Knowledge/"])]
    assert found[:1] == ["frontmatter"] if rule == "frontmatter" else found == [rule], found


def test_an_agents_write_where_the_vault_lints_is_advisory_but_frontmatter_is_needed(app, owner, work, curator):
    url = f"{API}/vaults/{work}/notes/Knowledge/Concepts"
    bare = curator.put(f"{url}/Bare.md", json={"body": "Just text.\n"})
    assert bare.status_code == 422 and bare.json()["error"]["code"] == "lint" and bare.json()["lint"][0]["rule"] == "frontmatter"
    loose = curator.put(f"{url}/Loose.md", json={"body": "---\ntitle: Loose\ntype: concept\n---\nNo sections.\n"})
    assert loose.status_code == 201 and {p["rule"] for p in loose.json()["lint"]} == {"dates", "related", "tags"}
    assert curator.put(f"{API}/vaults/{work}/notes/Daily/2026-11-04.md", json={"body": "Not linted.\n"}).json().get("lint") is None
    assert owner.put(f"{UI}/vaults/{work}/notes/Knowledge/Concepts/Mine.md", json={"body": "Yours: never linted.\n"}).status_code == 201
    asked = curator.post(f"{API}/vaults/{work}/lint", json={"path": "Knowledge/Concepts/Sunk cost.md", "body": GOOD})
    assert asked.status_code == 200 and asked.json() == {"problems": []}
    assert curator.tool("lint_note", vault_id=work, path="Knowledge/Concepts/X.md", body="x")[1]["problems"][0]["rule"] == "frontmatter"


def test_the_ingest_tools_are_the_routes(app, owner, orchestrator, work, curator):
    made = job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    assert {"ingest_inputs", "finish_ingest", "lint_note"} <= run.names()
    failed, got = run.tool("ingest_inputs", job="daily")
    assert not failed and got == inputs(run)
    monday = got["sources"][0]
    failed, done = run.tool("finish_ingest", job_id=made["id"], sources=[filed(MONDAY, monday["sha"], work, followups=[{"title": "Send the memo"}])])
    assert not failed and done["ledger"][0]["outcome"] == "filed"
    assert [e["title"] for e in owner.get(f"{UI}/unplanned").json()["entries"]] == ["Send the memo"]


# --- a Reader article as a source --------------------------------------------------------------------------------

R = f"{UI}/reading"
NOW = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
ARTICLE = "<p>Base rates beat stories. Most forecasts ignore them entirely.</p><p>Write the base rate down first.</p>"
PASSAGE = "Most forecasts ignore them entirely."
RATES = "Knowledge/Concepts/Base rates, again.md"


@pytest.fixture
def reader_curator(app, owner, work) -> Agent:
    """A curator with the Reader's scope too, which its job's Reader sources need (restricted, as any agent with it is)."""
    made = owner.post(f"{UI}/agents", json={"name": "curator", "scopes": ["write", "reading"], "vault_grants": [{"vault_id": work, "level": "write"}]})
    assert made.status_code == 201, made.text
    c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
    c.id = made.json()["id"]
    return c


@pytest.fixture
def run(app, owner, orchestrator, reader_curator) -> Agent:
    return run_as(app, owner, orchestrator, reader_curator)


def article(conn, owner, passages: tuple[str, ...] = (), title="An article on base rates", html=ARTICLE) -> str:
    doc = reading.add_document(conn, NOW, title=title, html=html)
    for p in passages:
        assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": p}).status_code == 201
    return doc


def add(owner, doc: str, reason: str = "") -> dict:
    r = owner.put(f"{R}/documents/{doc}/knowledge", json={"reason": reason})
    assert r.status_code == 200, r.text
    return r.json()


def reader_job(owner, work, name="daily") -> dict:
    return job(owner, work, name=name, reader_vault_id=work)


def articles(agent, name="daily") -> list[dict]:
    return [s for s in inputs(agent, name)["sources"] if s["kind"] == "article"]


def report(doc: str, sha: str, **more) -> dict:
    return {"document_id": doc, "sha": sha, "outcome": "filed", **more}


def test_a_queued_article_is_a_source_with_its_text_highlights_notes_and_reason(owner, conn, work, run):
    reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]
    assert owner.patch(f"{R}/highlights/{highlight['id']}", json={"notes": "This is the point."}).status_code == 200
    add(owner, doc, "For the repositioning work")
    [source] = articles(run)
    assert (source["kind"], source["document_id"], source["title"], source["target_vault_id"], source["scope"], source["truncated"]) == (
        "article", doc, "An article on base rates", work, ["work"], False)
    assert "Write the base rate down first." in source["text"] and source["reason"] == "For the repositioning work" and len(source["sha"]) == 40
    assert source["highlights"] == [{"id": highlight["id"], "content": PASSAGE, "notes": "This is the point."}] and source["highlights_lead"] is True
    assert [c["path"] for c in source["candidates"]] == ["Knowledge/Concepts/Base rates.md"]  # the job's vault's notes it names


def test_with_no_highlights_it_is_still_a_source_and_the_article_leads(owner, conn, work, run):
    reader_job(owner, work)
    add(owner, article(conn, owner))
    [source] = articles(run)
    assert source["highlights"] == [] and source["highlights_lead"] is False and source["reason"] == ""


def test_the_queue_is_yours_no_agent_or_run_token_may_add_undo_or_read_it(owner, conn, work, reader_curator, run):
    reader_job(owner, work)
    doc = article(conn, owner)
    url = f"{R}/documents/{doc}/knowledge"
    for agent in (reader_curator, run):
        assert agent.put(f"{API}/reading/documents/{doc}/knowledge", json={"reason": "x"}).status_code == 404  # no such route at /api/v1
        assert agent.put(url, json={}).status_code in (401, 403)  # /ui/api: a session of yours, not a bearer token
        assert agent.delete(url).status_code in (401, 403)
        assert agent.get(url).status_code in (401, 403)
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_add_undo_add_again_and_where_it_stands(owner, conn, work, reader_curator):
    doc = article(conn, owner)
    assert owner.get(f"{R}/documents/{doc}/knowledge").json() == {"document_id": doc, "state": "none", "reason": "", "queued_at": None, "available": False,
                                                                 "agents_exist": True, "setup_complete": False}
    assert owner.put(f"{R}/documents/{doc}/knowledge", json={}).json()["error"]["code"] == "no_job"
    reader_job(owner, work)
    assert add(owner, doc)["state"] == "waiting"
    assert owner.get(f"{R}/documents").json()["documents"][0]["knowledge"] == "waiting"
    reasoned = add(owner, doc, "  A better reason  ")  # the reason is edited, and it keeps its place
    assert reasoned["reason"] == "A better reason" and reasoned["state"] == "waiting"
    undone = owner.delete(f"{R}/documents/{doc}/knowledge")
    assert undone.status_code == 200 and undone.json()["state"] == "none"
    assert owner.get(f"{R}/documents").json()["documents"][0]["knowledge"] is None
    assert add(owner, doc)["state"] == "waiting"
    assert reader_curator.get(f"{API}/reading/documents").json()["documents"][0]["knowledge"] is None  # the queue is yours


def test_refused_a_reason_too_long_and_a_book(owner, conn, work, reader_curator):
    reader_job(owner, work)
    doc = article(conn, owner)
    assert owner.put(f"{R}/documents/{doc}/knowledge", json={"reason": "x" * 201}).status_code == 422
    assert owner.put(f"{R}/documents/{doc}/knowledge", json={"nope": 1}).status_code == 422
    book = highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
        "test", "book:One", "One", (highlighted.Mark("hl:0", "A line.", location=1, location_type="location", created_at="2026-01-01T00:00:00Z"),),
        author="Mara Example", origin="kindle", source_url=None), NOW, NOW.date()).document
    assert owner.put(f"{R}/documents/{book}/knowledge", json={}).status_code == 422


def test_only_one_job_takes_the_readers_articles(owner, work, reader_curator):
    curator = reader_curator
    made = reader_job(owner, work)
    second = owner.post(JOBS, json={"name": "other", "agent_id": curator.id, "reader_vault_id": work, "sources": made["sources"]})
    assert second.status_code == 409 and second.json()["error"]["code"] == "reader_job_exists"
    assert owner.post(JOBS, json={"name": "bad", "agent_id": curator.id, "reader_vault_id": 999, "sources": made["sources"]}).status_code == 422
    assert owner.put(f"{JOBS}/{made['id']}", json={"name": "daily", "agent_id": curator.id, "reader_vault_id": work, "sources": made["sources"]}).status_code == 200  # itself


def test_a_filed_article_leaves_the_queue_and_comes_again_only_if_it_changed(app, owner, orchestrator, conn, work, reader_curator, run):
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc, "A reason")
    assert owner.get(f"{R}/documents/{doc}/knowledge").json()["state"] == "waiting"
    [source] = articles(run)
    assert owner.get(f"{R}/documents/{doc}/knowledge").json()["state"] == "working"  # the run took it
    url = f"{API}/ingest/{made['id']}"
    first = run.post(url, json={"sources": [report(doc, source["sha"], outcome="skipped")]})
    assert first.status_code == 200, first.text
    assert (first.json()["ledger"][0]["document_id"], first.json()["ledger"][0]["vault_id"], first.json()["ledger"][0]["title"]) == (doc, work, "An article on base rates")
    assert run.post(url, json={"sources": [report(doc, source["sha"], outcome="skipped")]}).json() == first.json()  # identical again: harmless
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0 and articles(run) == []
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "done"}).status_code in (200, 204)
    # Added again, unchanged: nothing new, so no source.
    assert owner.get(f"{R}/documents/{doc}/knowledge").json()["state"] == "none" and add(owner, doc, "A reason")["state"] == "done"
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0 and articles(reader_curator) == []
    # A new highlight makes it a new version: added again, it's a source.
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Write the base rate down first."}).status_code == 201
    assert add(owner, doc, "A reason")["state"] == "waiting"
    [again] = articles(reader_curator)
    assert again["sha"] != source["sha"] and {h["content"] for h in again["highlights"]} == {PASSAGE, "Write the base rate down first."}
    # So does a new reason, on what was filed.
    second_run = run_as(app, owner, orchestrator, reader_curator)
    assert articles(second_run) == [again]
    assert second_run.post(url, json={"sources": [report(doc, again["sha"], outcome="skipped")]}).status_code == 200
    assert add(owner, doc, "A reason, reconsidered")["state"] == "waiting"
    assert articles(second_run)[0]["reason"] == "A reason, reconsidered"


def test_a_reason_edited_while_the_report_is_checked_stays_queued_with_it(owner, conn, work, run, monkeypatch):
    """Finish checked an article's version, then took its queue row off in its write all the same. A reason edited
    between the two (Add to knowledge again, in another tab) must stay queued, with the new reason, for the next run."""
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc, "A reason")
    [source] = articles(run)
    shown = reading.documents_shown

    def meanwhile(c, doc_ids):
        if doc_ids == [doc]:  # the report's read of its article, once
            monkeypatch.setattr(reading, "documents_shown", shown)
            with db.write(conn):
                conn.execute("UPDATE reader_queue SET reason = ? WHERE document_id = ?", ("A reason, reconsidered", doc))
        return shown(c, doc_ids)

    monkeypatch.setattr(reading, "documents_shown", meanwhile)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert [tuple(r) for r in conn.execute("SELECT document_id, reason FROM reader_queue")] == [(doc, "A reason, reconsidered")]
    [again] = articles(run)
    assert again["reason"] == "A reason, reconsidered" and again["sha"] != source["sha"]


def test_a_highlight_added_after_the_report_is_checked_stays_queued(owner, conn, work, run, monkeypatch):
    """As a reason edited meanwhile. The check is done, its version the one reported; a highlight added before the
    write is a newer version, still to do."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    [source] = articles(run)
    text = ingest._text

    def meanwhile(html):  # after the report's read of its article, before its write
        monkeypatch.setattr(ingest, "_text", text)
        assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 201
        return text(html)

    monkeypatch.setattr(ingest, "_text", meanwhile)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 1
    assert [h["content"] for h in articles(run)[0]["highlights"]] == [PASSAGE]


def test_a_reason_edited_while_the_queue_is_read_stays_queued_with_it(owner, conn, work, run, monkeypatch):
    """On the inputs side: `queued` found the ledger has an article's version, then `_take` took its row off in its
    write all the same. A reason edited between the two must stay queued, with the new reason, for the next look."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [source] = articles(run)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 201  # newer: the report keeps the row
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    [highlight] = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"]
    assert owner.delete(f"{R}/highlights/{highlight['id']}").status_code == 204  # back to the version reported: done
    text = ingest._text

    def meanwhile(html):  # after the queue's read, before _take's write
        monkeypatch.setattr(ingest, "_text", text)
        with db.write(conn):
            conn.execute("UPDATE reader_queue SET reason = ? WHERE document_id = ?", ("A reason, reconsidered", doc))
        return text(html)

    monkeypatch.setattr(ingest, "_text", meanwhile)
    assert articles(run) == []  # as read, the ledger had it
    assert [tuple(r) for r in conn.execute("SELECT document_id, reason FROM reader_queue")] == [(doc, "A reason, reconsidered")]
    [again] = articles(run)
    assert again["reason"] == "A reason, reconsidered" and again["sha"] != source["sha"]


def test_an_article_back_to_a_version_the_ledger_has_leaves_the_queue(app, owner, orchestrator, conn, work, reader_curator, run):
    """The control: `_take` checks a finished row again under its write lock, and one still as `queued` read it goes,
    once no run has it."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [source] = articles(run)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 201
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    [highlight] = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"]
    assert owner.delete(f"{R}/highlights/{highlight['id']}").status_code == 204
    assert articles(run) == []
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "done"}).status_code in (200, 204)
    assert articles(run_as(app, owner, orchestrator, reader_curator)) == []
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_a_run_keeps_what_it_holds_when_it_goes_back_to_a_version_the_ledger_has(app, owner, orchestrator, conn, work, reader_curator, run):
    """`_take` took a finished row off even while a run held it. A run that has the newer version, which then goes
    back to one the ledger has, must still be able to report the one it was given; the row goes once no run has it."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [first] = articles(run)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, first["sha"], outcome="skipped")]}).status_code == 200
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "done"}).status_code in (200, 204)
    assert add(owner, doc, "A reason, reconsidered")["state"] == "waiting"  # no longer the version the ledger has
    later = run_as(app, owner, orchestrator, reader_curator)
    [second] = articles(later)
    assert add(owner, doc, "A reason")["state"] == "working"  # back to the first: done, as read, but `later` has it
    assert articles(later) == []
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 1
    done = later.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, second["sha"], outcome="skipped")]})
    assert done.status_code == 200, done.text
    assert later.post(f"{API}/runs/{later.run_id}/end", json={"status": "ok", "summary": "done"}).status_code in (200, 204)
    assert articles(run_as(app, owner, orchestrator, reader_curator)) == []
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_an_article_with_more_highlights_than_are_shown_leaves_the_queue(owner, conn, work, run, monkeypatch):
    """The version a report is checked against, and the one checked again under the write lock, read the
    highlights `queued` read: those shown, the first SHOWN_MAX. Read whole, an article over it never matched its own
    version, so it was never served again nor taken off."""
    made = reader_job(owner, work)
    doc = article(conn, owner, ("Base rates beat stories.", PASSAGE, "Write the base rate down first."))
    add(owner, doc, "A reason")
    monkeypatch.setattr(highlights, "SHOWN_MAX", 2)
    [source] = articles(run)
    assert len(source["highlights"]) == 2
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
    assert add(owner, doc, "A reason")["state"] == "done"


def test_a_highlight_added_while_an_article_is_added_again_is_queued_with_it(owner, conn, work, run, monkeypatch):
    """Put_knowledge worked out an article's version, then answered `done` in its write all the same, as the ledger
    had that version. A highlight added between the two is a newer version: it's queued, with that highlight."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [source] = articles(run)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    version = ingest._version

    def meanwhile(*args):  # after put_knowledge's read of the article, before its write
        monkeypatch.setattr(ingest, "_version", version)
        assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 201
        return version(*args)

    monkeypatch.setattr(ingest, "_version", meanwhile)
    assert add(owner, doc, "A reason")["state"] == "waiting"
    assert [h["content"] for h in articles(run)[0]["highlights"]] == [PASSAGE]


def test_a_reason_set_while_an_article_is_added_again_without_one_stays(owner, conn, work, run, monkeypatch):
    """Put_knowledge with no reason took the queued one before its write lock, and wrote it back over a reason set
    between the two (Add to knowledge in another tab). No reason given replaces none: the newer one stays, and is served."""
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    version = ingest._version

    def meanwhile(*args):  # after put_knowledge's read of the queue row, before its write
        monkeypatch.setattr(ingest, "_version", version)
        assert add(owner, doc, "A better reason")["reason"] == "A better reason"
        return version(*args)

    monkeypatch.setattr(ingest, "_version", meanwhile)
    assert add(owner, doc)["reason"] == "A better reason"
    assert articles(run)[0]["reason"] == "A better reason"


def test_an_article_added_in_another_tab_while_added_again_without_a_reason_keeps_that_reason(owner, conn, work, run, monkeypatch):
    """Its other path: with no queue row when put_knowledge reads, the reason it falls back on is the last the curator
    reported. A row another tab queues before the write keeps its own reason, which is the one served."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [source] = articles(run)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
    version = ingest._version

    def meanwhile(*args):  # after put_knowledge's read found no row, before its write
        monkeypatch.setattr(ingest, "_version", version)
        assert add(owner, doc, "Tab two")["reason"] == "Tab two"
        return version(*args)

    monkeypatch.setattr(ingest, "_version", meanwhile)
    assert add(owner, doc)["reason"] == "Tab two"
    assert articles(run)[0]["reason"] == "Tab two"


def test_an_article_reported_while_added_again_without_a_reason_is_queued_again_and_leaves_next_run(owner, conn, work, run, monkeypatch):
    """As an earlier issue left it: a row taken off between put_knowledge's read and its write (the run reported it) isn't there
    to keep, so it's queued again, needlessly, with the reason read. Harmless: the ledger has that version, so the next
    `ingest_inputs` serves nothing and takes the row off."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc, "A reason")
    [source] = articles(run)
    version = ingest._version

    def meanwhile(*args):
        monkeypatch.setattr(ingest, "_version", version)
        assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
        assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
        return version(*args)

    monkeypatch.setattr(ingest, "_version", meanwhile)
    assert {k: v for k, v in add(owner, doc).items() if k in ("document_id", "state", "reason")} == {"document_id": doc, "state": "waiting", "reason": "A reason"}
    assert articles(run) == []
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_a_highlight_added_while_the_run_read_it_stays_queued(owner, conn, work, run):
    """As a note edited mid-run: the version reported is in the ledger, the newer one is still to do."""
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    [source] = articles(run)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": PASSAGE}).status_code == 201
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 1
    assert [h["content"] for h in articles(run)[0]["highlights"]] == [PASSAGE]


LONG_ARTICLE = ARTICLE + "<p>" + "Filler about base rates and their uses. " * 80 + "</p>"


def test_an_article_too_large_to_send_comes_in_pages_its_highlights_from_list_highlights_and_its_report_takes_them(owner, conn, work, run, monkeypatch):
    """Get_document has no highlights for an agent, so a paged article's come from list_highlights, the same ones,
    each of which its report may name."""
    made = job(owner, work, name="reading", patterns=("Nothing/**",), reader_vault_id=work)
    doc = article(conn, owner, (PASSAGE, "Write the base rate down first."), html=LONG_ARTICLE)
    add(owner, doc, "For the forecast")
    monkeypatch.setattr(ingest, "ANSWER_MAX", 2_000)
    [source] = articles(run, "reading")
    assert (source["paged"], source["text"], source["highlights"], source["highlights_lead"], source["reason"]) == (True, None, None, True, "For the forecast")
    text, offset = [], 0
    while offset is not None:
        page = run.get(f"{API}/reading/documents/{doc}", params={"format": "text", "offset": offset, "max_chars": 1_000}).json()
        text, offset = text + [page["text"]], page["next_offset"]
    assert len("".join(text)) == source["length"] and "Filler about base rates" in text[-1] and len(text) > 1
    marks, offset = [], 0
    while offset is not None:
        page = run.get(f"{API}/reading/highlights", params={"document_id": doc, "limit": 1, "offset": offset}).json()
        marks, offset = marks + page["highlights"], page["next_offset"]
    assert [h["id"] for h in marks] == [h["id"] for h in owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"]] and len(marks) == 2
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    done = run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "highlights": [h["id"] for h in marks]}])]})
    assert done.status_code == 200, done.text
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_an_article_and_its_highlights_longer_than_a_run_can_read_come_truncated_not_paged(owner, conn, work, run, monkeypatch):
    """PAGED_MAX counts what list_highlights would page too."""
    job(owner, work, name="reading", patterns=("Nothing/**",), reader_vault_id=work)
    doc = article(conn, owner, (PASSAGE,), html=LONG_ARTICLE)
    add(owner, doc)
    monkeypatch.setattr(ingest, "ANSWER_MAX", 2_000)
    text = articles(run, "reading")[0]["length"]
    monkeypatch.setattr(ingest, "PAGED_MAX", text + len(PASSAGE) - 1)  # its text fits; with its highlight it doesn't
    [source] = articles(run, "reading")
    assert (source["truncated"], source["paged"], source["title"]) == (True, False, "An article on base rates")


def test_only_the_articles_a_batch_holds_are_taken_the_others_still_wait_and_can_be_undone(owner, conn, work, run, monkeypatch):
    """What's served is decided once, so Undo is refused only for what the run was given."""
    job(owner, work, name="reading", patterns=("Nothing/**",), reader_vault_id=work)
    docs = [article(conn, owner, title=f"An article {n}", html=LONG_ARTICLE) for n in range(2)]
    for d in docs:
        add(owner, d)
    monkeypatch.setattr(ingest, "ANSWER_MAX", 6_000)  # one at its length, not two
    [source] = articles(run, "reading")
    other = next(d for d in docs if d != source["document_id"])
    assert source["paged"] is False and inputs(run, "reading")["pending"] == 2
    assert owner.get(f"{R}/documents/{source['document_id']}/knowledge").json()["state"] == "working"
    assert owner.get(f"{R}/documents/{other}/knowledge").json()["state"] == "waiting"
    made = owner.get(JOBS).json()["jobs"][0]
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(source["document_id"], source["sha"], outcome="skipped")]}).status_code == 200
    [then] = articles(run, "reading")  # the same run reads on: the other, taken now in its turn, its report taken too
    assert then["document_id"] == other and owner.get(f"{R}/documents/{other}/knowledge").json()["state"] == "working"
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(other, then["sha"], outcome="skipped")]}).status_code == 200
    assert articles(run, "reading") == [] and conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_an_article_a_batch_doesnt_hold_can_still_be_undone(owner, conn, work, run, monkeypatch):
    job(owner, work, name="reading", patterns=("Nothing/**",), reader_vault_id=work)
    docs = [article(conn, owner, title=f"An article {n}", html=LONG_ARTICLE) for n in range(2)]
    for d in docs:
        add(owner, d)
    monkeypatch.setattr(ingest, "ANSWER_MAX", 6_000)
    [source] = articles(run, "reading")
    other = next(d for d in docs if d != source["document_id"])
    assert owner.delete(f"{R}/documents/{other}/knowledge").status_code == 200


def test_a_run_that_doesnt_report_it_leaves_it_pending(app, owner, orchestrator, conn, work, reader_curator, run):
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    [source] = articles(run)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "failed", "summary": "crashed"}).status_code in (200, 204)
    assert owner.get(f"{R}/documents/{doc}/knowledge").json()["state"] == "waiting"  # that run is over: waiting again
    assert articles(reader_curator) == [source]
    assert articles(run_as(app, owner, orchestrator, reader_curator)) == [source]


def test_undo_is_refused_once_a_run_has_it_and_allowed_when_that_run_ends(owner, conn, work, run):
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    articles(run)
    refused = owner.delete(f"{R}/documents/{doc}/knowledge")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "taken"
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "ok"}).status_code in (200, 204)
    assert owner.delete(f"{R}/documents/{doc}/knowledge").json()["state"] == "none"


def test_a_document_deleted_while_queued_leaves_the_queue(app, owner, orchestrator, conn, work, reader_curator):
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    run = run_as(app, owner, orchestrator, reader_curator)
    assert articles(run) == [] and inputs(run)["pending"] == 3  # the notes still wait; the article doesn't, and doesn't count
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
    assert owner.get(f"{R}/documents/{doc}/knowledge").status_code == 404


def test_a_document_deleted_once_taken_is_still_reported_as_it_was(app, owner, orchestrator, conn, work, reader_curator):
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc)
    run = run_as(app, owner, orchestrator, reader_curator)
    [source] = articles(run)
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    done = run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]})
    assert done.status_code == 200, done.text
    assert done.json()["ledger"][0]["document_id"] == doc and done.json()["ledger"][0]["title"] is None
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_too_large_comes_with_no_text_and_truncated_for_review(owner, conn, work, run, monkeypatch):
    reader_job(owner, work)
    add(owner, article(conn, owner))
    monkeypatch.setattr(ingest.vault, "NOTE_MAX", 10)
    [source] = articles(run)
    assert source["truncated"] is True and source["text"] == "" and source["candidates"] == []


def test_an_article_with_no_text_to_page_and_too_much_besides_comes_by_its_id_never_paged(owner, conn, work, run, monkeypatch):
    """`truncated` and `paged` never both: with no text to read in pages, what doesn't fit goes to review."""
    job(owner, work, name="reading", patterns=("Nothing/**",), reader_vault_id=work)
    doc = article(conn, owner, (PASSAGE,))
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]
    assert owner.patch(f"{R}/highlights/{highlight['id']}", json={"notes": "A long note. " * 150}).status_code == 200
    add(owner, doc)
    monkeypatch.setattr(ingest.vault, "NOTE_MAX", 10)
    monkeypatch.setattr(ingest, "ANSWER_MAX", 1_000)  # room for it without its highlights, not with them
    got = run.get(f"{API}/ingest/inputs", params={"job": "reading"})
    [source] = got.json()["sources"]
    assert source == {"kind": "article", "document_id": doc, "sha": source["sha"], "updated": source["updated"], "target_vault_id": work,
                      "title": "An article on base rates", "text": "", "truncated": True, "paged": False} and len(got.content) <= 1_000


def test_a_job_cant_be_saved_to_take_articles_its_agent_cant_read(owner, work, curator):
    body = {"name": "daily", "agent_id": curator.id, "reader_vault_id": work, "sources": [{"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}]}
    refused = owner.post(JOBS, json=body)
    assert refused.status_code == 422 and "curator" in refused.json()["error"]["message"]
    made = owner.post(JOBS, json=body | {"reader_vault_id": None}).json()
    assert owner.put(f"{JOBS}/{made['id']}", json=body).status_code == 422


def test_an_agent_that_loses_reading_still_files_its_notes_only_the_articles_wait(app, owner, orchestrator, conn, work, reader_curator):
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json=cleared(owner, {"scopes": ["write"]}, reader_curator.id)).status_code == 200
    run = run_as(app, owner, orchestrator, reader_curator)
    got = inputs(run)
    assert {s["kind"] for s in got["sources"]} == {"note"} and len(got["sources"]) == 3 and "Reading" in got["articles_waiting"]
    assert owner.get(f"{R}/documents/{doc}/knowledge").json()["state"] == "waiting"  # not taken: Undo still works
    monday = next(s for s in got["sources"] if s["path"] == MONDAY)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work)]}).status_code == 200
    refused = run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, "0" * 40)]})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "scope"


def test_an_article_queued_while_the_call_runs_never_reaches_an_agent_without_reading(owner, conn, work, reader_curator, monkeypatch):
    """Whether articles may be served is decided from the scope and the vault, never from the queue, which can fill mid-call."""
    reader_job(owner, work)
    doc = article(conn, owner)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json=cleared(owner, {"scopes": ["write"]}, reader_curator.id)).status_code == 200
    notes_of = ingest.pending

    def queued_meanwhile(*args):
        waiting = notes_of(*args)
        add(owner, doc)
        return waiting

    monkeypatch.setattr(ingest, "pending", queued_meanwhile)
    got = inputs(reader_curator)
    assert {s["kind"] for s in got["sources"]} == {"note"} and "Reading" in got["articles_waiting"] and got["pending"] == 3


def test_an_empty_queue_says_nothing_about_articles(owner, work, reader_curator):
    reader_job(owner, work)
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json=cleared(owner, {"scopes": ["write"]}, reader_curator.id)).status_code == 200
    assert "articles_waiting" not in inputs(reader_curator)


def test_re_adding_with_no_reason_keeps_the_reason_filed(app, owner, orchestrator, conn, work, reader_curator, run):
    """One tap on an article filed with a reason means no new reason, not an empty one: unchanged, it isn't filed again."""
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc, "A reason")
    [source] = articles(run)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 200
    assert add(owner, doc)["state"] == "done"
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Write the base rate down first."}).status_code == 201
    assert {k: v for k, v in add(owner, doc).items() if k in ("document_id", "state", "reason")} == {"document_id": doc, "state": "waiting", "reason": "A reason"}  # a change: the reason stays
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "ok"}).status_code in (200, 204)
    assert add(owner, doc, "  ")["reason"] == "A reason"  # queued, and no new one: the one it has
    assert articles(run_as(app, owner, orchestrator, reader_curator))[0]["reason"] == "A reason"


# --- getting an article's text ---


def test_a_document_with_no_text_comes_truncated_for_review(owner, conn, work, run):
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    with db.write(conn):
        conn.execute("DELETE FROM item WHERE remote_key = ?", (f"text:{doc}",))
    [source] = articles(run)
    assert source["truncated"] is True and source["text"] == ""


def test_a_document_archived_since_is_still_read(owner, conn, work, run):
    """You queued it, then archived it: loam keeps an archived document's text, and the curator reads it."""
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    assert owner.patch(f"{R}/documents/{doc}", json={"location": "archive"}).status_code == 200
    [source] = articles(run)
    assert "Write the base rate down first." in source["text"] and source["truncated"] is False


# --- when the job or its vault goes ---


def test_the_queue_goes_with_the_last_job_that_took_it(owner, conn, work, reader_curator):
    made = reader_job(owner, work)
    add(owner, article(conn, owner))
    body = {k: made[k] for k in ("name", "agent_id", "sources")}
    assert owner.put(f"{JOBS}/{made['id']}", json=body | {"reader_vault_id": work}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 1  # still takes them
    assert owner.put(f"{JOBS}/{made['id']}", json=body | {"reader_vault_id": None}).status_code == 200
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0
    assert owner.put(f"{JOBS}/{made['id']}", json=body | {"reader_vault_id": work}).status_code == 200
    add(owner, article(conn, owner, title="Another"))
    assert owner.delete(f"{JOBS}/{made['id']}").status_code == 204
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_a_vault_that_went_cant_be_queued_for_and_doesnt_stop_the_jobs_notes(app, owner, orchestrator, conn, monkeypatch, remote, work, reader_curator):
    home_remote = VaultRemote(monkeypatch, url="https://github.test/owner/home.git", env="TEST_HOME_TOKEN", alongside=remote, notes={"Garden/Soil.md": "# Soil\n"})
    home = connect(owner, home_remote, name="Home", tags=("personal",))
    grants = [{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}]
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"vault_grants": grants}).status_code == 200
    job(owner, work, reader_vault_id=home)
    queued_before, later = article(conn, owner), article(conn, owner, title="Later")
    assert add(owner, queued_before)["state"] == "waiting"  # `available` asks for more than a job (tests/test_knowledge_setup.py)
    assert owner.delete(f"/ui/api/integrations/{home}").status_code == 204
    state = owner.get(f"{R}/documents/{later}/knowledge").json()
    assert state["available"] is False and owner.put(f"{R}/documents/{later}/knowledge", json={}).json()["error"]["code"] == "no_job"
    got = inputs(run_as(app, owner, orchestrator, reader_curator))
    assert {s["kind"] for s in got["sources"]} == {"note"} and len(got["sources"]) == 3 and "gone" in got["articles_waiting"]
    assert owner.get(f"{R}/documents/{queued_before}/knowledge").json()["state"] == "waiting"  # and it can still be undone
    assert owner.delete(f"{R}/documents/{queued_before}/knowledge").json()["state"] == "none"


# --- what the run was served ---


def test_an_undo_that_lands_while_the_run_reads_isnt_served(owner, conn, work, run, monkeypatch):
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    built = ingest._document_source

    def undone_meanwhile(*args):
        out = built(*args)
        assert owner.delete(f"{R}/documents/{doc}/knowledge").json()["state"] == "none"
        return out

    monkeypatch.setattr(ingest, "_document_source", undone_meanwhile)
    assert articles(run) == [] and conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_a_highlight_deleted_mid_run_doesnt_refuse_the_report(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc)
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    [source] = articles(run)
    assert owner.delete(f"{R}/highlights/{highlight}").status_code == 204
    url = f"{API}/ingest/{made['id']}"
    unserved = report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "highlights": ["z" * 26]}])
    assert run.post(url, json={"sources": [unserved]}).status_code == 422
    done = run.post(url, json={"sources": [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "highlights": [highlight]}])]})
    assert done.status_code == 200, done.text
    assert done.json()["ledger"][0]["notes"][0]["highlights"] == [highlight]


def test_a_document_deleted_mid_run_is_checked_against_what_it_served_not_taken_at_its_word(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc)
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    [source] = articles(run)
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    inputs(run)  # the run asks again: its row isn't tidied away while it has it
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 1
    url = f"{API}/ingest/{made['id']}"
    assert run.post(url, json={"sources": [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "highlights": ["z" * 26]}])]}).status_code == 422
    done = run.post(url, json={"sources": [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "highlights": [highlight]}])]})
    assert done.status_code == 200, done.text
    assert conn.execute("SELECT count(*) FROM reader_queue").fetchone()[0] == 0


def test_only_the_run_it_was_served_to_may_report_it(app, owner, orchestrator, conn, work, reader_curator):
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    source = articles(reader_curator)[0]  # read with its own token: nothing taken
    run = run_as(app, owner, orchestrator, reader_curator)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="skipped")]}).status_code == 422


def test_sentences_and_highlights_are_stored_for_every_kind_and_a_note_not_committed_is_refused(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc)
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    url = f"{API}/ingest/{made['id']}"
    wrote = run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])})
    assert wrote.status_code == 201, wrote.text
    [source] = articles(run)
    monday = next(s for s in inputs(run)["sources"] if s.get("path") == MONDAY)
    good = {"vault_id": work, "path": RATES, "changed": "Added the base-rate-first rule.", "highlights": [highlight]}
    # A note this run didn't commit is refused, and so is a highlight that isn't this article's or a highlight on a note.
    for sources in ([report(doc, source["sha"], notes=[{"vault_id": work, "path": RESULTING, "changed": "x"}])],
                    [report(doc, source["sha"], notes=[{**good, "highlights": ["z" * 26]}])],
                    [filed(MONDAY, monday["sha"], work, notes=[good])]):
        assert run.post(url, json={"sources": sources}).status_code == 422, sources
    assert conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 0
    done = run.post(url, json={"sources": [report(doc, source["sha"], notes=[good]),
                                           filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RATES, "changed": "Linked Monday."}])]})
    assert done.status_code == 200, done.text
    by_kind = {r["document_id"] is None: r["notes"][0] for r in done.json()["ledger"]}
    assert by_kind[False]["changed"] == "Added the base-rate-first rule." and by_kind[False]["highlights"] == [highlight]
    assert by_kind[True]["changed"] == "Linked Monday." and "highlights" not in by_kind[True]


def test_a_source_is_one_thing_or_the_other_and_too_long_a_sentence_is_refused(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    [source] = articles(run)
    url = f"{API}/ingest/{made['id']}"
    for body in ([{"document_id": doc, "vault_id": work, "path": MONDAY, "sha": source["sha"], "outcome": "filed"}],
                 [{"sha": source["sha"], "outcome": "filed"}],
                 [{"vault_id": work, "sha": source["sha"], "outcome": "filed"}],
                 [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES, "changed": "x" * 301}])],
                 [report("z" * 26, "0" * 40)]):  # not queued
        assert run.post(url, json={"sources": body}).status_code == 422, body


def test_a_review_of_an_article_shows_in_needs_you_with_its_document(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    [source] = articles(run)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="review", reason="Too long to read whole")]}).status_code == 200
    [row] = owner.get(f"{UI}/ingest/review").json()["review"]
    assert (row["document_id"], row["title"], row["vault_id"], row["reason"]) == (doc, "An article on base rates", work, "Too long to read whole")


def test_the_ingest_tools_report_an_article_too(owner, conn, work, run):
    made = reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    failed, got = run.tool("ingest_inputs", job="daily")
    source = next(s for s in got["sources"] if s["kind"] == "article")
    assert not failed
    failed, done = run.tool("finish_ingest", job_id=made["id"], sources=[report(doc, source["sha"], outcome="skipped")])
    assert not failed and done["ledger"][0]["document_id"] == doc


# --- what came of it: the receipt and the changelog ---------------------------------------------------------------


def replace(agent, vault_id: int, path: str, more: str, api: str = API) -> None:
    """Change a note as it is now, by `agent`: a run's write is in its audit, yours is a commit of loam (me)."""
    now = agent.get(f"{api}/vaults/{vault_id}/notes/{path}").json()
    r = agent.put(f"{api}/vaults/{vault_id}/notes/{path}", json={"body": now["body"] + more, "etag": now["etag"]})
    assert r.status_code == 200, r.text


def filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run) -> tuple[dict, str]:
    """The curator's run reports an article: a note it made, one it changed, and a question for you (review)."""
    made = reader_job(owner, work)
    doc = article(conn, owner, (PASSAGE,))
    add(owner, doc)
    [source] = articles(run)
    highlight = source["highlights"][0]["id"]
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    replace(run, work, RESULTING, "\nSee also base rates.\n")
    wrote = [{"vault_id": work, "path": RATES, "changed": "Says to write the base rate down first.", "highlights": [highlight]},
             {"vault_id": work, "path": RESULTING, "changed": "Links the base rate as the guard against resulting."}]
    done = run.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], outcome="review", reason="Work or home? <b>Both</b>", notes=wrote)]})
    assert done.status_code == 200, done.text
    return made, doc


def test_the_receipt_says_what_an_article_added_and_what_needs_you(owner, conn, work, run):
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    [filing] = owner.get(f"{R}/documents/{doc}/receipt").json()["filings"]
    assert filing["source"] == {"kind": "article", "vault_id": work, "path": None, "document_id": doc, "title": "An article on base rates", "type": None}
    assert (filing["outcome"], filing["reason"], filing["agent"], filing["job"], filing["resolved_at"]) == ("review", "Work or home? <b>Both</b>", "curator", "daily", None)
    assert [(n["path"], n["title"], n["type"], n["created"], n["changed"]) for n in filing["notes"]] == [
        (RATES, "Base rates, again", "concept", True, "Says to write the base rate down first."),
        (RESULTING, "Resulting", "concept", False, "Links the base rate as the guard against resulting.")]
    # Its list row says the same in short; once you decide the question, it says that.
    listed = owner.get(f"{R}/documents").json()["documents"][0]
    assert (listed["knowledge"], listed["knowledge_added"]) == (None, {"outcome": "review", "resolved_at": None, "created": 1, "updated": 1})
    assert owner.post(f"{UI}/ingest/review/{filing['id']}", json={"outcome": "dismissed", "kind": "source"}).status_code == 200
    assert owner.get(f"{R}/documents").json()["documents"][0]["knowledge_added"]["outcome"] == "dismissed"


def test_an_article_filed_twice_shows_the_latest_first_and_the_earlier_still(app, owner, orchestrator, conn, work, reader_curator, run):
    made, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "ok"}).status_code in (200, 204)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Write the base rate down first."}).status_code == 201
    add(owner, doc)
    again = run_as(app, owner, orchestrator, reader_curator)
    [source] = articles(again)
    replace(again, work, RATES, "\nA second highlight, filed.\n")
    assert again.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], notes=[{"vault_id": work, "path": RATES}])]}).status_code == 200
    filings = owner.get(f"{R}/documents/{doc}/receipt").json()["filings"]
    assert [(f["outcome"], [(n["created"], n["changed"]) for n in f["notes"]]) for f in filings] == [
        ("filed", [(False, None)]), ("review", [(True, "Says to write the base rate down first."), (False, "Links the base rate as the guard against resulting.")])]
    assert owner.get(f"{R}/documents").json()["documents"][0]["knowledge_added"] == {"outcome": "filed", "resolved_at": None, "created": 0, "updated": 1}


def test_the_receipt_and_the_changelog_are_yours_alone(owner, conn, work, reader_curator, run):
    doc = article(conn, owner)
    for agent in (reader_curator, run):
        assert agent.get(f"{API}/reading/documents/{doc}/receipt").status_code == 404  # no such route at /api/v1
        assert agent.get(f"{API}/ingest/changelog").status_code == 404
        assert agent.get(f"{R}/documents/{doc}/receipt").status_code in (401, 403)  # /ui/api: a session of yours, not a bearer token
        assert agent.get(f"{UI}/ingest/changelog").status_code in (401, 403)
    assert owner.get(f"{R}/documents/{'z' * 26}/receipt").status_code == 404
    assert owner.get(f"{UI}/ingest/changelog", params={"vault_id": 999}).status_code == 404
    assert reader_curator.get(f"{API}/reading/documents").json()["documents"][0]["knowledge_added"] is None


def test_the_changelog_groups_a_day_by_source_and_shows_the_rest_as_commits(app, owner, conn, monkeypatch, remote, work, run):
    made, _ = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    monday = next(s for s in inputs(run)["sources"] if s.get("path") == MONDAY)
    replace(run, work, ANA, "\nMet about the pricing review.\n")
    assert run.patch(f"{API}/vaults/{work}/notes/Knowledge/log.md", json={"append": "\n## [2026-11-09] ingest | Monday\n"}).status_code == 200  # for no source
    wrote = [{"vault_id": work, "path": ANA, "changed": "Met about pricing."}]
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=wrote)]}).status_code == 200
    replace(owner, work, TUESDAY, "\nYour own line.\n", api=UI)
    remote.write(".obsidian/workspace.json", "{}")  # git's and Obsidian's folders are hidden from you too
    sync(app, work)
    day = owner.get(f"{UI}/ingest/changelog").json()
    sources = [e for e in day["entries"] if e["kind"] == "source"]
    assert [(e["source"]["kind"], e["source"]["path"], e["source"]["document_id"] is not None) for e in sources] == [("note", MONDAY, False), ("article", None, True)]
    assert [(n["title"], n["created"], n["changed"]) for n in sources[0]["notes"]] == [("Ana Novak", False, "Met about pricing.")]
    assert sources[1]["outcome"] == "review" and [n["path"] for n in sources[1]["notes"]] == [RATES, RESULTING]
    # The run's reported writes are in their sources; the rest stand alone: your edit, its log line, the repository as it came.
    commits = [(e["provenance"], e["agent"], e["paths"]) for e in day["entries"] if e["kind"] == "commit"]
    assert commits == [("owner", None, [TUESDAY]), ("agent", "curator", ["Knowledge/log.md"]), ("owner", None, sorted(WORK))]
    assert [e["at"] for e in day["entries"]] == sorted((e["at"] for e in day["entries"]), reverse=True) and day["older"] is None
    # One vault in scope: only its day.
    other = connect(owner, VaultRemote(monkeypatch, url="https://github.test/owner/other.git", env="TEST_OTHER_TOKEN", alongside=remote,
                                       notes={"Garden/Soil.md": "# Soil\n"}), name="Other", tags=("personal",))
    assert [(e["kind"], e["paths"]) for e in owner.get(f"{UI}/ingest/changelog", params={"vault_id": other}).json()["entries"]] == [("commit", ["Garden/Soil.md"])]
    assert owner.get(f"{UI}/ingest/changelog", params={"vault_id": work}).json()["entries"] == day["entries"]


def test_show_older_goes_to_the_day_before_with_something_in_it(owner, conn, work, run):
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    with db.write(conn):
        conn.execute("UPDATE ingest SET at = '2026-10-01T09:00:00.000Z' WHERE document_id = ?", (doc,))
    day = owner.get(f"{UI}/ingest/changelog").json()
    assert [e["kind"] for e in day["entries"]] == ["commit"]  # the repository as it came; the run's writes are their source's, a month ago
    assert day["older"] == "2026-10-01T09:00:00.000Z"
    before = owner.get(f"{UI}/ingest/changelog", params={"before": day["older"]}).json()
    assert (before["from"], before["to"], before["older"]) == ("2026-09-30T09:00:00.000Z", "2026-10-01T09:00:00.000Z", None)
    assert [(e["kind"], e["source"]["document_id"]) for e in before["entries"]] == [("source", doc)]
    assert owner.get(f"{UI}/ingest/changelog", params={"before": "2026-10-01T09:00:00"}).status_code == 422  # a time with its zone
    assert owner.get(f"{UI}/ingest/changelog", params={"before": "0001-01-01T00:00:00Z"}).status_code == 422  # and a date git could have


def laptop_commit(remote, path: str, text: str, when: datetime | None = None, pull: bool = True) -> str:
    """Obsidian Git on the laptop: a commit (dated `when`, author and committer, when given), pushed; `pull=False`
    commits before pulling, so the pull is a merge with what loam pushed meanwhile. The commit's sha."""
    if pull:
        remote.pull()
    (remote.mac / path).parent.mkdir(parents=True, exist_ok=True)
    (remote.mac / path).write_text(text)
    stamp = {"GIT_AUTHOR_DATE": f"@{int(when.timestamp())} +0000", "GIT_COMMITTER_DATE": f"@{int(when.timestamp())} +0000"} if when else {}
    env = {"PATH": "/usr/bin:/bin", "HOME": str(remote.mac), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Owner", "GIT_AUTHOR_EMAIL": "owner@example.org",
           "GIT_COMMITTER_NAME": "Owner", "GIT_COMMITTER_EMAIL": "owner@example.org", **stamp}
    run = lambda *args: subprocess.run([REAL_GIT, *args], cwd=remote.mac, env=env, check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    run("add", "-A")
    run("commit", "-q", "-m", "vault backup")
    sha = run("rev-parse", "HEAD")
    if not pull:
        run("pull", "-q", "--no-rebase", "--no-edit", "origin", "main")
    run("push", "-q", "origin", "HEAD:main")
    return sha


def plain(day: dict) -> list[tuple[str, list[str]]]:
    return [(e["provenance"], e["paths"]) for e in day["entries"] if e["kind"] == "commit"]


def test_a_day_is_the_commits_made_in_it_whatever_their_order_and_older_passes_what_a_report_explains(app, owner, conn, remote, work, curator):
    """The laptop's commits can be dated out of order: a day holds those made in it however the history runs, and Show
    older's next page is the newest commit before it that shows on its own, not one a run's report accounts for."""
    now = datetime.now(UTC)
    old_at, later_at = now - timedelta(days=3), now - timedelta(days=2)
    laptop_commit(remote, "Inputs/Old.md", "# Old\n", old_at)
    later = laptop_commit(remote, "Knowledge/Concepts/Later.md", "# Later\n", later_at)
    sync(app, work)
    made = job(owner, work)
    # A run's write two days ago that its report, today, accounts for (the audit and the ledger as finish_ingest keeps them).
    with db.write(conn):
        conn.execute("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha) VALUES (?, ?, 4242, ?, ?, 'create', ?)",
                     (store.now_iso(later_at), curator.id, work, "Knowledge/Concepts/Later.md", later))
        conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, notes_json, at) VALUES (?, 4242, ?, ?, ?, ?, 'filed', ?, ?)",
                     (made["id"], curator.id, work, MONDAY, "0" * 40, json.dumps([{"vault_id": work, "path": "Knowledge/Concepts/Later.md", "commit": later}]), store.now_iso()))
    day = owner.get(f"{UI}/ingest/changelog").json()
    assert plain(day) == [("owner", sorted(WORK))]  # the repository as it came, under two commits dated before it
    assert [(n["path"], n["created"]) for e in day["entries"] if e["kind"] == "source" for n in e["notes"]] == [("Knowledge/Concepts/Later.md", True)]
    assert day["older"] == store.now_iso(datetime.fromtimestamp(int(old_at.timestamp()), UTC))  # Later's is the report's, today
    before = owner.get(f"{UI}/ingest/changelog", params={"before": day["older"]}).json()
    assert (plain(before), before["older"]) == ([("owner", ["Inputs/Old.md"])], None)


def test_a_note_a_run_made_then_changed_is_its_sources_and_added(owner, conn, work, run):
    made = job(owner, work)
    monday = next(s for s in inputs(run)["sources"] if s["path"] == MONDAY)
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    replace(run, work, RATES, "\nAnd once more.\n")
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RATES}])]}).status_code == 200
    day = owner.get(f"{UI}/ingest/changelog").json()
    assert plain(day) == [("owner", sorted(WORK))]  # neither of the run's two commits stands alone
    assert [(n["path"], n["created"]) for e in day["entries"] if e["kind"] == "source" for n in e["notes"]] == [(RATES, True)]


def test_a_merge_on_the_laptop_leaves_the_runs_commits_its_own(app, owner, conn, remote, work, run):
    """Obsidian Git commits, then pulls with a merge: loam's commits from meanwhile are on the merge's second parent.
    They're still the run's, and the merge is no one's change."""
    made = job(owner, work)
    monday = next(s for s in inputs(run)["sources"] if s["path"] == MONDAY)
    assert run.put(f"{API}/vaults/{work}/notes/{RATES}", json={"body": note("Base rates, again", "concept", ["Resulting", "Base rates"])}).status_code == 201
    laptop_commit(remote, TUESDAY, "# Tuesday\nEdited on the laptop before it pulled.\n", pull=False)
    sync(app, work)
    assert len(remote.read(RATES)) and "laptop" in remote.read(TUESDAY)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RATES}])]}).status_code == 200
    day = owner.get(f"{UI}/ingest/changelog").json()
    assert sorted(plain(day)) == sorted([("owner", [TUESDAY]), ("owner", sorted(WORK))])  # the laptop's commit, the repository as it came
    assert [(n["path"], n["created"]) for e in day["entries"] if e["kind"] == "source" for n in e["notes"]] == [(RATES, True)]
    # The vault's own list of commits is the first parent's, as before: the merge, with what it brought.
    assert RATES in owner.get(f"{UI}/vaults/{work}/changes").json()["changes"][0]["paths"]


def test_show_older_takes_the_newest_commit_before_the_day_not_gits_first(app, owner, remote, work):
    """A phone with its clock behind: the head is today, its parent three days ago, that one's parent yesterday, before the
    day. Git gives the parent first; the next page is still yesterday's, so that commit is shown."""
    now = datetime.now(UTC)
    yesterday = laptop_commit(remote, "Inputs/Yesterday.md", "# Yesterday\n", now - timedelta(hours=30))
    laptop_commit(remote, "Inputs/Phone.md", "# Phone\n", now - timedelta(days=3))
    laptop_commit(remote, "Inputs/Today.md", "# Today\n")
    sync(app, work)
    day = owner.get(f"{UI}/ingest/changelog").json()
    assert sorted(plain(day)) == sorted([("owner", ["Inputs/Today.md"]), ("owner", sorted(WORK))])
    assert day["older"] == store.now_iso(datetime.fromtimestamp(int((now - timedelta(hours=30)).timestamp()), UTC))
    before = owner.get(f"{UI}/ingest/changelog", params={"before": day["older"]}).json()
    assert [(e["sha"], e["paths"]) for e in before["entries"]] == [(yesterday, ["Inputs/Yesterday.md"])]
    assert before["older"] is not None  # the phone's, three days ago, the page after


# --- back to the source --------------------------------------------------------------------------------------------

SOURCES = f"{UI}/ingest/sources"


def sources_of(owner, vault_id: int, path: str) -> list[dict]:
    r = owner.get(SOURCES, params={"vault_id": vault_id, "path": path})
    assert r.status_code == 200, r.text
    return r.json()["sources"]


def shortly(sources: list[dict]) -> list[tuple]:
    return [(s["kind"], s["path"], s["document_id"], s["title"], s["highlight"], s["gone"]) for s in sources]


def test_a_note_reports_its_sources_latest_first_at_the_highlight_it_came_from(owner, conn, work, run):
    made, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    monday = next(s for s in inputs(run)["sources"] if s.get("path") == MONDAY)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RESULTING}])]}).status_code == 200
    with db.write(conn):  # its byline, as an article saved from the web has it
        conn.execute("UPDATE item SET data_json = json_set(data_json, '$.author', 'A. Writer', '$.site_name', 'example.org') WHERE remote_key = ?",
                     (f"doc:{doc}",))
    [rates] = sources_of(owner, work, RATES)
    assert rates == {"kind": "article", "vault_id": None, "path": None, "document_id": doc, "title": "An article on base rates", "highlight": highlight,
                     "gone": False, "at": rates["at"], "author": "A. Writer", "site": "example.org"}
    # Two sources, the daily note reported after the article, whose report named no highlight for this note: the article.
    assert shortly(sources_of(owner, work, RESULTING)) == [("note", MONDAY, None, "2026-11-02", None, False),
                                                          ("article", None, doc, "An article on base rates", None, False)]
    assert [(s["author"], s["site"]) for s in sources_of(owner, work, RESULTING)] == [(None, None), ("A. Writer", "example.org")]  # a note has none
    assert sources_of(owner, work, ANA) == []


def test_a_highlight_gone_falls_back_to_the_article_and_an_article_gone_says_so(owner, conn, work, run):
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    highlight = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    assert owner.delete(f"{R}/highlights/{highlight}").status_code == 204
    assert shortly(sources_of(owner, work, RATES)) == [("article", None, doc, "An article on base rates", None, False)]
    assert owner.delete(f"{R}/documents/{doc}").status_code == 204
    assert shortly(sources_of(owner, work, RATES)) == [("article", None, doc, "An article on base rates", None, True)]  # by the title it was filed with
    assert [(s["author"], s["site"]) for s in sources_of(owner, work, RATES)] == [(None, None)]  # gone: unknown


def test_an_article_filed_twice_is_one_source_at_the_latest_highlight_still_there(app, owner, orchestrator, conn, work, reader_curator, run):
    made, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    first = owner.get(f"{R}/highlights", params={"document_id": doc}).json()["highlights"][0]["id"]
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", "summary": "ok"}).status_code in (200, 204)
    assert owner.post(f"{R}/documents/{doc}/highlights", json={"content": "Write the base rate down first."}).status_code == 201
    add(owner, doc)
    again = run_as(app, owner, orchestrator, reader_curator)
    [source] = articles(again)
    second = next(h["id"] for h in source["highlights"] if h["id"] != first)
    replace(again, work, RATES, "\nA second highlight, filed.\n")
    wrote = [{"vault_id": work, "path": RATES, "highlights": [second]}]
    assert again.post(f"{API}/ingest/{made['id']}", json={"sources": [report(doc, source["sha"], notes=wrote)]}).status_code == 200
    assert [s["highlight"] for s in sources_of(owner, work, RATES)] == [second]
    assert owner.delete(f"{R}/highlights/{second}").status_code == 204
    assert [s["highlight"] for s in sources_of(owner, work, RATES)] == [first]  # the earlier report's, still there


def test_a_source_in_a_hidden_path_is_never_shown_one_in_yours_is_and_a_note_gone_says_so(owner, conn, work, curator):
    made = job(owner, work)
    wrote = json.dumps([{"vault_id": work, "path": RESULTING, "commit": "0" * 40}])
    with db.write(conn):
        for run_id, path in ((1, ".obsidian/workspace.md"), (2, "Daily/Gone.md"), (3, "Private/Ana.md"), (4, RESULTING)):  # the last, itself
            conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, notes_json, at) VALUES (?, ?, ?, ?, ?, ?, 'filed', ?, ?)",
                         (made["id"], run_id, curator.id, work, path, "0" * 40, wrote, store.now_iso()))
    # Obsidian's folder is hidden from you too; your own hidden path is yours to see (no item, but there); a note deleted is
    # gone; a note filed from itself is no way back.
    assert shortly(sources_of(owner, work, RESULTING)) == [("note", "Private/Ana.md", None, "Ana", None, False),
                                                          ("note", "Daily/Gone.md", None, "Gone", None, True)]
    assert owner.get(SOURCES, params={"vault_id": work, "path": ".obsidian/workspace.json"}).status_code == 404
    assert owner.get(SOURCES, params={"vault_id": 999, "path": RESULTING}).status_code == 404
    assert owner.get(SOURCES, params={"vault_id": work, "path": "../outside.md"}).status_code == 422


def test_sources_are_yours_alone_and_an_agents_note_tools_never_name_them(owner, conn, work, reader_curator, run):
    """Decided: no agent learns a note's Reader source from loam, not even one with `reading`: get_note and its tool
    answer as before, and the relation is your route's alone. (What the curator wrote into the note is the vault's.)"""
    _, doc = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    params = {"vault_id": work, "path": RATES}
    for agent in (reader_curator, run):
        assert agent.get(f"{API}/ingest/sources", params=params).status_code == 404  # no such route at /api/v1
        assert agent.get(SOURCES, params=params).status_code in (401, 403)  # /ui/api: a session of yours, not a bearer token
        got = agent.get(f"{API}/vaults/{work}/notes/{RATES}")
        assert got.status_code == 200 and doc not in got.text and "An article on base rates" not in got.text
    failed, got = run.tool("get_note", vault_id=work, path=RATES)
    assert not failed and doc not in json.dumps(got) and "An article on base rates" not in json.dumps(got)
    assert sources_of(owner, work, RATES)[0]["document_id"] == doc


def test_what_was_filed_from_your_reading_is_counted_by_when_it_was_reported(owner, conn, work, run):
    made, _ = filed_with_a_note_made_one_changed_and_a_question(owner, conn, work, run)
    monday = next(s for s in inputs(run)["sources"] if s.get("path") == MONDAY)
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(MONDAY, monday["sha"], work, notes=[{"vault_id": work, "path": RESULTING}])]}).status_code == 200
    now = datetime.now(UTC)
    # The article: a question for you, not filed (yet), its notes one added and one updated; the daily note isn't your reading.
    assert ingest.filed_from_reading(conn, store.now_iso(now - timedelta(hours=1)), store.now_iso(now + timedelta(hours=1))) == {
        "articles": 0, "added": 1, "updated": 1, "review": 1}
    assert ingest.filed_from_reading(conn, store.now_iso(now + timedelta(hours=1)), store.now_iso(now + timedelta(hours=2))) == {
        "articles": 0, "added": 0, "updated": 0, "review": 0}


def test_a_vault_syncing_leaves_its_source_linked_and_only_a_vault_deleted_is_gone(owner, conn, monkeypatch, remote, work, curator):
    other_remote = VaultRemote(monkeypatch, url="https://github.test/owner/other.git", env="TEST_OTHER_TOKEN", alongside=remote, notes={"Daily/Sunday.md": "# Sunday\n"})
    other = connect(owner, other_remote, name="Other", tags=("personal",))
    made = job(owner, work)
    wrote = json.dumps([{"vault_id": work, "path": RESULTING, "commit": "0" * 40}])
    with db.write(conn):
        for run_id, vault_id in ((1, 999), (2, other)):
            conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, notes_json, at) VALUES (?, ?, ?, ?, 'Daily/Sunday.md', ?, 'filed', ?, ?)",
                         (made["id"], run_id, curator.id, vault_id, "0" * 40, wrote, store.now_iso()))
    access = ingest.notes.access

    def syncing(c, request, vault_id, need="read"):
        if vault_id == other:
            raise ApiError(503, "vault_busy", "The vault is syncing; try again in a moment")
        return access(c, request, vault_id, need)

    monkeypatch.setattr(ingest.notes, "access", syncing)
    assert [(s["vault_id"], s["path"], s["gone"]) for s in sources_of(owner, work, RESULTING)] == [(other, "Daily/Sunday.md", False), (999, "Daily/Sunday.md", True)]


def reading_row(conn, job_id: int, agent: int, run_id: int, doc: str, outcome: str, wrote: list[tuple[str, str]], at: str) -> None:
    """A run's report on an article as finish_ingest keeps it, and its audit: each note `create`d or `update`d by the run."""
    for path, action in wrote:
        conn.execute("INSERT INTO note_log (at, agent_id, run_id, vault_id, path, action, commit_sha) VALUES (?, ?, ?, 1, ?, ?, ?)", (at, agent, run_id, path, action, "0" * 40))
    conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, notes_json, at, document_id) VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?)",
                 (job_id, run_id, agent, f"{doc}{at}", "0" * 40, outcome, json.dumps([{"vault_id": 1, "path": p, "commit": "0" * 40} for p, _ in wrote]), at, doc))


def test_each_note_counts_once_and_an_article_by_its_latest_report(owner, conn, work, curator):
    """Three articles in one run: A makes K/X.md, B updates it, C updates it and K/Y.md. That's one note added and one
    updated, not three and one. A later run updating X keeps it added; an article's latest report is what it counts as."""
    made = job(owner, work)
    first, second, end = "2026-11-09T21:00:00.000Z", "2026-11-09T22:00:00.000Z", "2026-11-10T05:00:00.000Z"
    with db.write(conn):
        reading_row(conn, made["id"], curator.id, 1, "a" * 26, "filed", [("K/X.md", "create")], first)
        reading_row(conn, made["id"], curator.id, 1, "b" * 26, "filed", [("K/X.md", "update")], first)
        reading_row(conn, made["id"], curator.id, 1, "c" * 26, "filed", [("K/X.md", "update"), ("K/Y.md", "update")], first)
    assert ingest.filed_from_reading(conn, "2026-11-09T05:00:00.000Z", end) == {"articles": 3, "added": 1, "updated": 1, "review": 0}
    with db.write(conn):
        reading_row(conn, made["id"], curator.id, 2, "d" * 26, "review", [("K/X.md", "update")], second)  # X again, in another run
        reading_row(conn, made["id"], curator.id, 2, "e" * 26, "skipped", [("K/Z.md", "update")], second)  # its note counts; it doesn't
        reading_row(conn, made["id"], curator.id, 2, "f" * 26, "dismissed", [("K/W.md", "update")], second)
        reading_row(conn, made["id"], curator.id, 3, "a" * 26, "review", [], second)  # A again, now asking you: no longer filed
    assert ingest.filed_from_reading(conn, "2026-11-09T05:00:00.000Z", end) == {"articles": 2, "added": 1, "updated": 3, "review": 2}


# --- held for their levels (ADR 0066) -------------------------------------------------------------------------

HOME_NOTES = {f"Inputs/Home {n}.md": f"# Home {n}\nA made-up line about composting.\n" for n in range(2)}
HOME_PATHS = list(HOME_NOTES)


def set_level(owner, vault_id: int, level: str) -> None:
    """A vault's level changed, with the code (ADR 0066)."""
    config = owner.get(f"{UI}/integrations/{vault_id}").json()["config"]
    r = owner.patch(f"{UI}/integrations/{vault_id}", json={"config": config | {"level": level}, "code": owner.code()})
    assert r.status_code == 200, r.text


def clear(owner, agent: Agent, clearance: str, **more) -> None:
    """An agent's clearance changed, with the code, and anything else in `more`."""
    r = owner.patch(f"{UI}/agents/{agent.id}", json={"clearance": clearance, "code": owner.code(), **more})
    assert r.status_code == 200, r.text


def run_level(conn, run) -> int:
    return conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0]


def held_rows(owner) -> list[dict]:
    return owner.get(f"{UI}/ingest/review").json()["held"]


def test_sources_above_their_target_vaults_level_are_held_until_it_is_raised_then_come_in_order(app, owner, orchestrator, monkeypatch, conn,
                                                                                                 remote, work, reader_curator):
    """A run writes only at its level or above, so a source whose level is above its target vault's can never
    be filed there. Work is lowered to standard: Home's notes (private) and the article (your library, restricted) are
    held, by vault and why, asked twice by the run; nothing of them served, recorded or taken, and the run isn't raised
    by them. Needs you says so in your words. Work raised to private with the code: they come,
    in their place, and Needs you is empty."""
    home, _ = home_vault(owner, monkeypatch, remote, HOME_NOTES, level="private")
    clear(owner, reader_curator, "private", vault_grants=[{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "read"}])
    set_level(owner, work, "standard")
    job(owner, work, reader_vault_id=work, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": work},
                                                     {"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}])
    doc = article(conn, owner)
    add(owner, doc)
    from_home = ingest.Held(work, "Work", ingest.LEVEL, "Home", "private", "standard")
    from_reading = ingest.Held(work, "Work", ingest.LEVEL, ingest.READING, "restricted", "standard")
    assert from_home.reason() == ("Work is standard and these sources from Home are private, so they can't be filed there: your owner can"
                                  " raise Work to private, lower Home to standard, or change the job's target")
    run = run_as(app, owner, orchestrator, reader_curator)
    for _ in range(2):  # asked again: the same
        got = inputs(run)
        assert [s["path"] for s in got["sources"]] == [MONDAY, TUESDAY] and got["pending"] == 2
        assert got["held"] == [{"vault_id": work, "name": "Work", "sources": 2, "reason": from_home.reason()},
                               {"vault_id": work, "name": "Work", "sources": 1, "reason": from_reading.reason()}]
    assert conn.execute("SELECT count(*) FROM ingest").fetchone()[0] == 0  # nothing recorded: each keeps its place
    assert conn.execute("SELECT run_id FROM reader_queue WHERE document_id = ?", (doc,)).fetchone()[0] is None  # not taken: Undo works
    assert run_level(conn, run) == 0  # only Work's standard notes were read: it still writes Work
    assert held_rows(owner) == [
        {"kind": "source", "job": "daily", "agent": "curator", "agent_id": reader_curator.id, "vault_id": work, "name": "Work", "sources": 2,
         "why": "level", "reading": False, "reason": from_home.reason("curator")},
        {"kind": "source", "job": "daily", "agent": "curator", "agent_id": reader_curator.id, "vault_id": work, "name": "Work", "sources": 1,
         "why": "level", "reading": True, "reason": from_reading.reason("curator")}]
    assert from_home.reason("curator") == ("Work is standard and these sources from Home are private, so they can't be filed there. Raise Work"
                                           " to private, lower Home to standard, or change the job's target.")
    set_level(owner, work, "private")
    released = inputs(reader_curator)
    assert released["held"] == [] and released["pending"] == 5
    assert [s["path"] for s in released["sources"] if s["kind"] == "note"] == [MONDAY, TUESDAY, *HOME_PATHS]  # in their place
    assert [s["document_id"] for s in released["sources"] if s["kind"] == "article"] == [doc]
    assert held_rows(owner) == []


def test_lowering_their_source_releases_them_too(owner, monkeypatch, remote, work, curator):
    """The other way out: Home lowered to Work's level, with the code, and its sources come."""
    home, _ = home_vault(owner, monkeypatch, remote, HOME_NOTES, level="private")
    clear(owner, curator, "private", vault_grants=[{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "read"}])
    job(owner, work, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": work}])
    held = ingest.Held(work, "Work", ingest.LEVEL, "Home", "private", "restricted")
    got = inputs(curator)
    assert got["sources"] == [] and got["pending"] == 0 and got["held"] == [{"vault_id": work, "name": "Work", "sources": 2, "reason": held.reason()}]
    assert [h["sources"] for h in held_rows(owner)] == [2]
    set_level(owner, home, "restricted")
    released = inputs(curator)
    assert [s["path"] for s in released["sources"]] == HOME_PATHS and released["held"] == []
    assert held_rows(owner) == []


def test_a_source_above_the_agents_clearance_is_held_with_its_own_reason_and_holds_up_nothing(app, owner, orchestrator, monkeypatch, conn, remote,
                                                                                              work, reader_curator):
    """A source the agent's clearance doesn't reach can't be read at all: Home raised to private above a curator cleared
    for restricted (its grant reads nothing), and your library raised too. Each is held, named by the vault it waits on
    (Home itself, as a source of one job and the target of another; Work for the article), with the clearance as the
    reason; Work's own notes come, where before the whole call was `403 clearance`. Its clearance raised, with the code,
    Home's come, after Work's (lowest level first); the article, private now, is held for Work's level instead, until
    your library is lowered again."""
    home, _ = home_vault(owner, monkeypatch, remote, HOME_NOTES, lint_paths=["Inputs/"])
    assert owner.patch(f"{UI}/agents/{reader_curator.id}", json={"vault_grants": [{"vault_id": work, "level": "write"},
                                                                                    {"vault_id": home, "level": "write"}]}).status_code == 200
    made = job(owner, work, reader_vault_id=work, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home},
                                                            {"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}])
    job(owner, work, name="back", sources=[{"vault_id": work, "patterns": ["Inputs/**"], "target_vault_id": home}])
    doc = article(conn, owner)
    add(owner, doc)
    set_level(owner, home, "private")
    assert owner.patch(f"{UI}/levels", json={"reading": "private", "code": owner.code()}).status_code == 200
    above = ingest.Held(home, "Home", ingest.CLEARANCE, "Home", "private", "restricted")
    library = ingest.Held(work, "Work", ingest.CLEARANCE, ingest.READING, "private", "restricted")
    assert above.reason() == "Home is private, above your clearance (restricted): your owner can raise your clearance to private, or lower Home to restricted"
    assert library.reason("curator") == ("Your reading library is private, above curator's clearance (restricted). Raise curator's"
                                         " clearance to private, or lower your reading library to restricted.")
    run = run_as(app, owner, orchestrator, reader_curator)
    got = inputs(run)
    assert [s["path"] for s in got["sources"]] == [MONDAY, TUESDAY] and "articles_waiting" not in got
    assert got["held"] == [{"vault_id": work, "name": "Work", "sources": None, "reason": library.reason()},  # yours to count (Needs you)
                           {"vault_id": home, "name": "Home", "sources": None, "reason": above.reason()}]
    back = inputs(run, "back")
    assert back["sources"] == [] and back["held"] == [{"vault_id": home, "name": "Home", "sources": None, "reason": above.reason()}]  # into Home
    assert run_level(conn, run) == 1  # Work's, read: nothing of Home's or your library's
    assert conn.execute("SELECT run_id FROM reader_queue WHERE document_id = ?", (doc,)).fetchone()[0] is None
    assert [(h["job"], h["vault_id"], h["sources"], h["reason"]) for h in held_rows(owner)] == [
        ("daily", work, 1, library.reason("curator")), ("daily", home, 2, above.reason("curator")), ("back", home, 1, above.reason("curator"))]
    clear(owner, reader_curator, "private")
    released = inputs(run)
    assert [s["path"] for s in released["sources"]] == [MONDAY, TUESDAY]  # restricted: Home's, private, wait for the next call
    report = {"sources": [filed(s["path"], s["sha"], work, outcome="skipped") for s in released["sources"]]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    released = inputs(run)
    assert [s["path"] for s in released["sources"]] == HOME_PATHS
    article_level = ingest.Held(work, "Work", ingest.LEVEL, ingest.READING, "private", "restricted")
    assert released["held"] == [{"vault_id": work, "name": "Work", "sources": 1, "reason": article_level.reason()}]
    assert [s["path"] for s in inputs(reader_curator, "back")["sources"]] == [READING]
    assert owner.patch(f"{UI}/levels", json={"reading": "restricted", "code": owner.code()}).status_code == 200
    assert [s["document_id"] for s in inputs(reader_curator)["sources"] if s["kind"] == "article"] == [doc]
    assert held_rows(owner) == []


def test_a_run_is_served_its_lowest_level_first_one_level_an_answer_so_it_files_everything(app, owner, orchestrator, monkeypatch, conn, remote,
                                                                                            work, curator):
    """A run's level only rises: one that read Home's private notes could no longer write Work, restricted. So the run is
    served Work's sources first, the one changed after Home's too, and nothing of Home's in that answer; it files them
    while restricted, then the next call serves Home's, filed into Home at private. Every source filed, none refused."""
    home, _ = home_vault(owner, monkeypatch, remote, HOME_NOTES, level="private", lint_paths=["Knowledge/"])
    clear(owner, curator, "private", vault_grants=[{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}])
    time.sleep(1.1)  # a later commit time than Home's
    remote.write("Daily/2026-11-04.md", "# Wednesday\nA made-up line about base rates.\n")
    sync(app, work)
    made = job(owner, work, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home},
                                     {"vault_id": work, "patterns": ["Daily/**"], "target_vault_id": work}])
    run = run_as(app, owner, orchestrator, curator)
    first = inputs(run)
    assert [s["path"] for s in first["sources"]] == [MONDAY, TUESDAY, "Daily/2026-11-04.md"] and first["pending"] == 5
    pricing = "Knowledge/Concepts/Pricing.md"
    assert run.put(f"{API}/vaults/{work}/notes/{pricing}", json={"body": note("Pricing", "concept", ["Resulting"])}).status_code == 201
    report = {"sources": [filed(s["path"], s["sha"], work, notes=[{"vault_id": work, "path": pricing}]) for s in first["sources"]]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert run_level(conn, run) == 1
    second = inputs(run)
    assert [s["path"] for s in second["sources"]] == HOME_PATHS
    soil = "Knowledge/Concepts/Soil.md"
    assert run.put(f"{API}/vaults/{home}/notes/{soil}", json={"body": note("Soil", "concept", ["Compost"])}).status_code == 201
    report = {"sources": [filed(s["path"], s["sha"], home, notes=[{"vault_id": home, "path": soil}]) for s in second["sources"]]}
    assert run.post(f"{API}/ingest/{made['id']}", json=report).status_code == 200
    assert run_level(conn, run) == 2 and inputs(run)["sources"] == []
    assert conn.execute("SELECT count(*) FROM ingest WHERE outcome = 'filed'").fetchone()[0] == 5


def test_a_source_served_to_a_run_already_above_its_target_is_refused_left_unreported_and_first_next_run(app, owner, orchestrator, monkeypatch,
                                                                                                         conn, remote, work, curator):
    """The lowest level first can't lower a run: one raised before its first call (here a get_note of Home's, private) is
    still served Work's restricted sources, and its write is `403 level`. Left unreported, as the tool says, the source
    comes first next run, whose write lands."""
    home, _ = home_vault(owner, monkeypatch, remote, HOME_NOTES, level="private")
    clear(owner, curator, "private", vault_grants=[{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "read"}])
    job(owner, work)
    run = run_as(app, owner, orchestrator, curator)
    assert run.get(f"{API}/vaults/{home}/notes/{HOME_PATHS[0]}").status_code == 200 and run_level(conn, run) == 2
    assert inputs(run)["sources"][0]["path"] == MONDAY
    pricing = {"body": note("Pricing", "concept", ["Resulting"])}
    refused = run.put(f"{API}/vaults/{work}/notes/Knowledge/Concepts/Pricing.md", json=pricing)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "level"
    assert run.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok"}).status_code == 200
    following = run_as(app, owner, orchestrator, curator)
    assert inputs(following)["sources"][0]["path"] == MONDAY  # nothing recorded: first again
    assert following.put(f"{API}/vaults/{work}/notes/Knowledge/Concepts/Pricing.md", json=pricing).status_code == 201


def test_an_older_higher_level_source_is_never_starved_by_newer_lower_ones(app, owner, orchestrator, monkeypatch, conn, remote, work, curator):
    """The cap takes the oldest sources first, and only then the lowest level first: with a cap of 2 and four newer
    restricted sources from Work, Home's older private one still comes in this run, once the restricted one beside it
    is reported. Sorted by level before the cap, Work's would fill every run while they keep coming."""
    home, _ = home_vault(owner, monkeypatch, remote, {HOME_PATHS[0]: HOME_NOTES[HOME_PATHS[0]]}, level="private", lint_paths=["Knowledge/"])
    clear(owner, curator, "private", vault_grants=[{"vault_id": work, "level": "write"}, {"vault_id": home, "level": "write"}])
    time.sleep(1.1)  # Work's are newer than Home's
    for n in range(4):
        remote.write(f"Later/Work {n}.md", f"# Work {n}\nA made-up line about resulting.\n")
    sync(app, work)
    made = job(owner, work, cap=2, sources=[{"vault_id": home, "patterns": ["Inputs/**"], "target_vault_id": home},
                                             {"vault_id": work, "patterns": ["Later/**"], "target_vault_id": work}])
    run = run_as(app, owner, orchestrator, curator)
    first = inputs(run)
    assert [s["path"] for s in first["sources"]] == ["Later/Work 0.md"] and first["pending"] == 5
    assert run.post(f"{API}/ingest/{made['id']}", json={"sources": [filed(s["path"], s["sha"], work, outcome="skipped") for s in first["sources"]]}).status_code == 200
    assert [s["path"] for s in inputs(run)["sources"]] == [HOME_PATHS[0]]


def test_a_private_note_is_held_below_private_and_never_a_candidate_and_unseen_below_its_clearance(app, owner, orchestrator, conn, remote, work,
                                                                                                    curator):
    """A #private note is `private` whatever its vault's level. In Work (restricted), one among the job's
    sources is held for a curator cleared `private` (it could never be filed there), in words that offer no untagging;
    another, in the knowledge folder, is never a candidate, so the run that files Work's sources stays restricted. To a
    curator cleared `restricted` neither exists."""
    remote.write("Daily/2026-11-04.md", "# Wednesday\nZebra clinic, the third floor. #private\n")
    remote.write("Knowledge/Concepts/Zebra clinic.md", note("Zebra clinic", "concept", ["Resulting", "Base rates"]).replace("type: concept", "type: concept\ntags: [private]"))
    remote.write(TUESDAY, "# Tuesday\nQuiet day. Read about base rates, then the Zebra clinic.\n")
    sync(app, work)
    job(owner, work)
    got = inputs(curator)  # restricted: neither exists
    # The order within a level follows `updated`, to the second: these are about holds, so compare them as sets
    assert sorted(s["path"] for s in got["sources"]) == sorted([MONDAY, TUESDAY, READING]) and got["held"] == []
    assert "Zebra clinic.md" not in str(got) and "third floor" not in str(got)
    clear(owner, curator, "private", vault_grants=[{"vault_id": work, "level": "write"}])
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run)
    held = ingest.Held(work, "Work", ingest.LEVEL, "Work", "private", "restricted", tagged=True)
    assert held.reason() == ("Work is restricted and these #private notes from Work are private, so they can't be filed there: your owner can"
                             " raise Work to private, or change the job's target")
    assert sorted(s["path"] for s in got["sources"]) == sorted([MONDAY, TUESDAY, READING])
    assert got["held"] == [{"vault_id": work, "name": "Work", "sources": 1, "reason": held.reason()}]
    tuesday = next(s for s in got["sources"] if s["path"] == TUESDAY)
    assert [c["path"] for c in tuesday["candidates"]] == ["Knowledge/Concepts/Base rates.md"]  # never the #private one
    assert "Zebra clinic.md" not in str(got) and "third floor" not in str(got) and run_level(conn, run) == 1


def test_restricted_sources_filed_into_a_restricted_vault_are_never_held(app, owner, orchestrator, conn, work, reader_curator):
    """The curator's ordinary case: Work's notes and your library, both restricted, filed into Work, restricted. Nothing
    held, everything served, and the run is restricted."""
    reader_job(owner, work)
    doc = article(conn, owner)
    add(owner, doc)
    run = run_as(app, owner, orchestrator, reader_curator)
    got = inputs(run)
    assert got["held"] == [] and sorted(str(s.get("path") or s["document_id"]) for s in got["sources"]) == sorted(map(str, [MONDAY, TUESDAY, READING, doc]))
    assert run_level(conn, run) == 1 and held_rows(owner) == []
