"""The index generated from frontmatter (loam.vault_index): rendered from the notes loam holds, by the vault's
configuration (its sections and rows), the same bytes for the same notes, committed only when they change and never in
a loop; no hidden note in it; an agent's write to it refused; the lint's index rules off for it, and the missing-summary
rule where the vault asks. GitHub is a bare repository on disk (tests/fake_vault.py). Every note here is made up."""

import random
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import pytest

from fake_vault import VaultRemote, large_notes
from test_integrations import drive, sync
from test_notes import connect, make, setup  # noqa: F401 (fixtures)
from test_vault_lint import index_of
from loam import db, lint, vault_index, vault_lint
from loam.http import ERROR_MAX
from loam.integrations import store, vault

API, UI = "/api/v1", "/ui/api"
URL = "https://github.test/someone/wiki.git"
INDEX, LOG, HOME = "Wiki/index.md", "Wiki/log.md", "Wiki/Home.md"
BASE, COST, JOURNAL = "Wiki/Concepts/Base rates.md", "Wiki/Concepts/opportunity cost.md", "Wiki/Models/Decision journal.md"
SECRET = "Private/Plans.md"


@pytest.fixture(autouse=True)
def at_once(monkeypatch):
    """A write's index at the next tick: the debounce (QUIET) has its own test."""
    monkeypatch.setattr(vault_index, "QUIET", timedelta(0))


def note(title: str, kind: str | None, summary: str | None = None) -> str:
    return ("---\n" + f"title: {title}\n" + (f"type: {kind}\n" if kind else "") + (f"summary: {summary}\n" if summary else "")
            + "created: 2026-01-05\nupdated: 2026-11-01\n---\n" + f"# {title}\nA made-up note.\n\n### Related to\n- [[Index]]\n- [[Base rates]]\n"
            "- [[Decision journal]]\n\n### Tags\n#example\n")


WIKI = {
    INDEX: "# Index\nWhat I keep by hand, before loam generates it.\n",
    LOG: "# Log\n",
    BASE: note("Base rates", "concept", "How often a thing happens in general."),
    COST: note("Opportunity cost", "concept", "What you give up by choosing."),
    JOURNAL: note("Decision journal", "mental-model", "Write decisions down before the outcome."),
    "Wiki/Overview.md": "# Overview\nMy commentary, by hand.\n",
    SECRET: note("Plans", "concept", "Nobody else's business."),
}
CONFIG = {"hidden_paths": ["Private/"], "append_only_paths": [LOG], "lint_paths": ["Wiki/"], "index_paths": [INDEX],
          "generated_index_paths": [INDEX], "index_section": "{type|Untyped}", "index_row": "- {link} ({type}): {summary}",
          "summary_paths": ["Wiki/"]}
HEADER = vault_index.HEADER
RENDERED = (HEADER + "\n## concept\n\n- [[Base rates]] (concept): How often a thing happens in general.\n"
            "- [[opportunity cost|Opportunity cost]] (concept): What you give up by choosing.\n"
            "\n## mental-model\n\n- [[Decision journal]] (mental-model): Write decisions down before the outcome.\n"
            "\n## Untyped\n\n- [[log]] (): \n- [[Overview]] (): \n").replace(" \n", "\n")


def config(**more) -> vault.VaultConfig:
    return vault.VaultConfig(url=URL, **(CONFIG | more))


def items(texts: dict[str, str]) -> dict[str, tuple[str, dict]]:
    """What loam holds of each note, as a sync makes it (vault.note): its title and frontmatter."""
    out = {}
    for path, text in texts.items():
        item = vault.note(path, "0" * 40, text.encode(), None, len(text))
        out[path] = (item.title, item.data["frontmatter"])
    return out


# --- configuration ------------------------------------------------------------------------------------------------------


def test_no_index_is_generated_unless_the_vault_names_one():
    plain = vault.VaultConfig(url=URL)
    assert plain.generated_index_paths == [] and plain.summary_paths == [] and plain.index_section == "{type}"


@pytest.mark.parametrize("more, why", [
    ({"generated_index_paths": ["Wiki/Other.md"]}, "name it in index_paths too"),
    ({"generated_index_paths": ["Wiki/"]}, "ending .md"),
    ({"index_paths": ["Private/index.md"], "generated_index_paths": ["Private/index.md"]}, "hidden, append-only"),
    ({"index_paths": [LOG], "generated_index_paths": [LOG]}, "hidden, append-only"),
    ({"index_paths": ["Wiki/AGENTS.md"], "generated_index_paths": ["Wiki/AGENTS.md"]}, "agents' instructions"),
    ({"index_row": "- {link"}, "write a brace as {{ or }}"),
    ({"index_row": "- {link}}"}, "write a brace as {{ or }}"),
    ({"index_row": "- {link}\n- {title}"}, "one line"),
    ({"index_section": "x" * 301}, "at most 300"),
    ({"index_row": "- a note"}, "a row needs a field"),
    ({"summary_paths": ["Daily/"]}, "isn't inside a lint path"),
])
def test_a_bad_configuration_is_refused_saying_why(more, why):
    with pytest.raises(ValueError, match=why.replace("{", r"\{").replace("}", r"\}").replace(".", r"\.")):
        config(**more)


def test_a_configuration_reads_in_any_case_and_unicode_form():
    found = config(index_paths=["wiki/INDEX.md"], index_row=" - {{{link}}} ", summary_paths=["Wiki/Concepts"])
    assert found.generated_index_paths == [INDEX] and found.index_row == "- {{{link}}}"


def test_settings_refuse_a_bad_configuration_with_a_clear_422(owner, monkeypatch):
    remote = VaultRemote(monkeypatch, url=URL, notes=WIKI)
    wiki = connect(owner, remote, name="Wiki", **CONFIG)
    saved = owner.get(f"{UI}/integrations/{wiki}").json()["config"]
    assert {k: saved[k] for k in CONFIG} == CONFIG
    r = owner.patch(f"{UI}/integrations/{wiki}", json={"code": owner.code(), "config": saved | {"generated_index_paths": ["Wiki/Elsewhere.md"]}})
    assert r.status_code == 422 and "name it in index_paths too" in r.json()["error"]["message"]


# --- rendering ----------------------------------------------------------------------------------------------------------


def test_the_rendering_is_its_notes_sorted_the_same_whatever_their_order():
    held = items(WIKI)
    del held[SECRET]  # hidden: never an item
    assert vault_index.render(config(), held, INDEX) == RENDERED
    shuffled = list(held.items())
    for seed in range(5):
        random.Random(seed).shuffle(shuffled)
        assert vault_index.render(config(), dict(shuffled), INDEX) == RENDERED


def test_rows_sort_by_title_in_any_case_and_form_then_path_and_a_link_reaches_its_note():
    texts = {INDEX: "", "Wiki/a/Zeta.md": note("zeta", "concept"), "Wiki/b/Zeta.md": note("Zeta", "concept"),
             "Wiki/Éclair.md": note("éclair", "concept"), "Wiki/Apple.md": note("Apple", "concept"), "Wiki/Eb.md": note("Eb", "concept"),
             "Wiki/Éa.md": note("Éa", "concept")}
    out = vault_index.render(config(index_section="", index_row="{link} · {folder}"), items(texts), INDEX)
    assert out == HEADER + ("\n[[Apple]] ·\n[[Éa]] ·\n[[Eb]] ·\n[[Éclair|éclair]] ·\n[[Wiki/a/Zeta|zeta]] · a\n"  # Éa with the e's, before Eb
                            "[[Wiki/b/Zeta|Zeta]] · b\n")  # by path when the titles tie


def test_each_note_is_listed_by_its_nearest_index_and_no_index_by_another():
    texts = {INDEX: "", "Wiki/Concepts/index.md": "", BASE: note("Base rates", "concept"), JOURNAL: note("Decision journal", "mental-model")}
    out = vault_index.render(config(index_paths=[INDEX, "Wiki/Concepts/index.md"], index_section="", index_row="{link}"), items(texts), INDEX)
    assert out == HEADER + "\n[[Decision journal]]\n"  # Base rates is the concepts index's; neither index is a row


def test_a_field_without_a_value_says_its_fallback_and_values_are_one_line():
    texts = {INDEX: "", BASE: "---\ntitle: Base rates\nsummary: |\n  Two\n  lines\ntags: [a, b]\n---\n"}
    out = vault_index.render(config(index_section="{type|Other}", index_row="- {title}: {summary} [{tags}] {{x}}"), items(texts), INDEX)
    assert out == HEADER + "\n## Other\n\n- Base rates: Two lines [a, b] {x}\n"


@pytest.mark.parametrize("path, title", [(BASE, "Base rates\n## Not a section"), (BASE, "Base rates\r## Not a section"),
                                         ("Wiki/Base\r## Not a section.md", "Base rates")])
def test_a_line_break_in_a_title_or_a_files_name_adds_no_line_to_the_index(path, title):
    held = {INDEX: ("index", {}), path: (title, {"type": "concept\r## Nor this"})}
    out = vault_index.render(config(index_row="- {link} {title} {name}"), held, INDEX)
    assert out.count("\n## ") == 1 and "\r" not in out and len(out.splitlines()) == len(HEADER.splitlines()) + 4, out


def test_a_link_keeps_the_spaces_of_its_notes_name():
    texts = {INDEX: "", "Wiki/A  B.md": note("A  B", "concept"), "Wiki/C\u00a0D.md": note("C\u00a0D", "concept")}
    out = vault_index.render(config(index_section="", index_row="- {link}"), items(texts), INDEX)
    assert out == HEADER + "\n- [[A  B]]\n- [[C\u00a0D]]\n"
    resolver = vault.Resolver(texts)
    assert resolver.resolve("A  B") == "Wiki/A  B.md" and resolver.resolve("C\u00a0D") == "Wiki/C\u00a0D.md"


def test_a_value_is_cut_as_list_notes_cuts_a_summary():
    out = vault_index.render(config(index_section="", index_row="{summary}"), {INDEX: ("index", {}), BASE: ("Base rates", {"summary": "x" * 400})}, INDEX)
    assert out == HEADER + "\n" + "x" * 299 + "…\n"


def test_rendering_two_thousand_notes_is_quick():

    """`due` renders at every tick: a vault of tests/fake_vault.py's scale must cost milliseconds, not seconds."""
    held = items(large_notes())
    start = time.perf_counter()
    out = vault_index.render(config(index_paths=["📘 Knowledge/index.md"], generated_index_paths=["📘 Knowledge/index.md"],
                                    lint_paths=["📘 Knowledge/"], summary_paths=[]), held, "📘 Knowledge/index.md")
    assert time.perf_counter() - start < 1.0 and out.count("\n- ") == 2_001  # the typed notes and the log


# --- the job: sync, render, commit -----------------------------------------------------------------------------------------


@pytest.fixture
def wiki_remote(monkeypatch):
    return VaultRemote(monkeypatch, url=URL, notes=WIKI)


@pytest.fixture
def wiki(owner, wiki_remote):
    return connect(owner, wiki_remote, name="Wiki", **CONFIG)


def tick(app):
    drive(app, app.state.scheduler.tick())
    drive(app, app.state.scheduler.wait_idle())


def commits(remote) -> int:
    return len(remote.log("--format=%H").split())


def due(app, later: timedelta = timedelta(0)) -> list[int]:
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return vault_index.due(conn, datetime.now(UTC) + later)


def test_a_sync_round_trip_renders_commits_once_and_never_loops(app, owner, wiki, wiki_remote):
    assert due(app) == [wiki]
    before = commits(wiki_remote)
    tick(app)
    assert wiki_remote.read(INDEX) == RENDERED and commits(wiki_remote) == before + 1
    assert wiki_remote.log("-1", "--format=%an <%ae> / %s") == f"loam (index) <index@localhost> / Update {INDEX}\n"
    assert owner.get(f"{UI}/vaults/{wiki}/notes/{INDEX}").json()["provenance"] == "unknown"
    # Its own commit, synced, renders the same bytes: nothing due, nothing committed, however often it goes round.
    for _ in range(3):
        sync(app, wiki)
        assert due(app) == []
        tick(app)
    assert commits(wiki_remote) == before + 1
    # A note added in Obsidian: its sync brings it, the next tick writes its row, and only that row changes.
    wiki_remote.write("Wiki/Concepts/Sunk cost.md", note("Sunk cost", "concept", "Spent is spent."))
    sync(app, wiki)
    tick(app)
    assert wiki_remote.read(INDEX) == RENDERED.replace("(concept): What you give up by choosing.\n",
                                                       "(concept): What you give up by choosing.\n- [[Sunk cost]] (concept): Spent is spent.\n")
    assert commits(wiki_remote) == before + 3 and due(app) == []


def test_an_index_loam_creates_and_one_you_edit_by_hand_is_put_back(app, owner, monkeypatch):
    remote = VaultRemote(monkeypatch, url=URL, notes={k: v for k, v in WIKI.items() if k != INDEX})
    wiki = connect(owner, remote, name="Wiki", **CONFIG)
    tick(app)
    assert remote.read(INDEX) == RENDERED and remote.log("-1", "--format=%s") == f"Create {INDEX}\n"
    remote.write(INDEX, RENDERED + "- A line of mine\n")  # in Obsidian
    sync(app, wiki)
    assert due(app) == [wiki]
    tick(app)
    assert remote.read(INDEX) == RENDERED


def test_an_agents_write_is_followed_within_a_tick_and_a_change_of_configuration_too(app, owner, wiki, wiki_remote, make):
    tick(app)
    agent = make("curator", {wiki: "write"})
    etag = agent.get(f"{API}/vaults/{wiki}/notes/{BASE}").json()["etag"]
    edited = agent.patch(f"{API}/vaults/{wiki}/notes/{BASE}", json={"etag": etag, "edits": [
        {"old": "summary: How often a thing happens in general.", "new": "summary: How often it happens to anyone."}]})
    assert edited.status_code == 200, edited.text
    assert due(app) == [wiki]  # no sync between: the write stored its item
    tick(app)
    assert "- [[Base rates]] (concept): How often it happens to anyone.\n" in wiki_remote.read(INDEX)
    saved = owner.get(f"{UI}/integrations/{wiki}").json()["config"]
    assert owner.patch(f"{UI}/integrations/{wiki}", json={"code": owner.code(), "config": saved | {"index_row": "- {link}"}}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())  # the sync a change of configuration starts
    tick(app)
    assert "- [[Base rates]]\n" in wiki_remote.read(INDEX)


def test_a_hidden_note_is_never_in_the_index_nor_reaches_an_agent_through_it(app, owner, wiki, wiki_remote, make):
    tick(app)
    assert "Plans" not in wiki_remote.read(INDEX) and "Nobody" not in wiki_remote.read(INDEX)
    agent = make("reader", {wiki: "read"})
    body = agent.get(f"{API}/vaults/{wiki}/notes/{INDEX}").json()["body"]
    assert "Plans" not in body and "Private" not in body


def test_a_private_note_is_never_a_row_of_the_index(app, owner, wiki, wiki_remote):
    """The index is read below `private`, so a #private note's title and summary never reach it, the tag in its
    frontmatter or its text; untagged, it's a row again."""
    tick(app)
    tagged = note("Zebra clinic", "concept", "Nobody else's business.").replace("---\n# ", "tags: [private]\n---\n# ", 1)
    wiki_remote.write("Wiki/Concepts/Zebra clinic.md", tagged)
    wiki_remote.write("Wiki/Concepts/Zebra billing.md", note("Zebra billing", "concept") + "\n#private\n")
    sync(app, wiki)
    tick(app)
    assert "Zebra" not in wiki_remote.read(INDEX) and "Base rates" in wiki_remote.read(INDEX)
    wiki_remote.write("Wiki/Concepts/Zebra clinic.md", note("Zebra clinic", "concept", "Now anyone's."))
    sync(app, wiki)
    tick(app)
    assert "[[Zebra clinic]]" in wiki_remote.read(INDEX) and "Zebra billing" not in wiki_remote.read(INDEX)


def test_the_index_waits_for_the_sync_that_tells_private_notes_after_the_deploy(app, owner, wiki, wiki_remote):
    """An item stored before part 3b has no `private`, so counts as #private; the index would lose every row and
    push that. It waits for the next sync, which lists the vault again (vault.RULES 5), then renders as before."""
    tick(app)
    rendered, before = wiki_remote.read(INDEX), commits(wiki_remote)
    assert "[[Base rates]]" in rendered
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE item SET data_json = json_remove(data_json, '$.private'), fetched_at = '2999-01-01T00:00:00Z'"
                     " WHERE item_type = 'note'")
        conn.execute("UPDATE integration_source SET cursor = json_set(cursor, '$.rules', 4) WHERE integration_id = ?", (wiki,))
    assert due(app) == []
    tick(app)
    assert commits(wiki_remote) == before and wiki_remote.read(INDEX) == rendered  # nothing emptied, nothing pushed
    sync(app, wiki)  # the relisting
    tick(app)
    assert wiki_remote.read(INDEX) == rendered and commits(wiki_remote) == before


def test_a_vault_loam_only_reads_generates_nothing_and_says_so_once(app, owner, wiki, wiki_remote):
    assert owner.patch(f"{UI}/integrations/{wiki}", json={"permission": "read"}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    before = commits(wiki_remote)
    for _ in range(2):
        assert due(app) == []
        tick(app)
    assert commits(wiki_remote) == before
    said = [r for r in owner.get(f"{UI}/integrations/{wiki}").json()["log"] if r["message"] == vault_index.READ_ONLY]
    assert len(said) == 1


def refusals(owner, wiki) -> list[str]:
    return [r["message"] for r in owner.get(f"{UI}/integrations/{wiki}").json()["log"] if (r["message"] or "").startswith("Generated index")]


def test_an_index_spelled_otherwise_in_the_vault_is_said_once_and_never_stops_the_vault(app, owner, monkeypatch):
    remote = VaultRemote(monkeypatch, url=URL, notes={k: v for k, v in WIKI.items() if k != INDEX})
    wiki = connect(owner, remote, name="Wiki", **CONFIG | {"index_paths": ["wiki/index.md"], "generated_index_paths": ["wiki/index.md"],
                                                          "summary_paths": []})
    for _ in range(2):
        tick(app)
    detail = owner.get(f"{UI}/integrations/{wiki}").json()
    assert detail["health"] == "ok" and detail["enabled"]  # a derived view: the vault syncs on
    said = refusals(owner, wiki)
    assert len(said) == 1 and said[0].startswith(vault_index.REFUSED) and "spelled otherwise" in said[0]
    assert due(app) == []  # until you save its settings again
    sync(app, wiki)
    saved = owner.get(f"{UI}/integrations/{wiki}").json()["config"]
    assert owner.patch(f"{UI}/integrations/{wiki}", json={"code": owner.code(), "config": saved | {"index_paths": [INDEX], "generated_index_paths": [INDEX]}}).status_code == 200
    drive(app, app.state.scheduler.wait_idle())
    tick(app)
    assert remote.read(INDEX) == RENDERED


def test_an_index_over_note_max_is_said_once_and_left_as_it_is(app, owner, wiki, wiki_remote, monkeypatch):
    monkeypatch.setattr(vault, "NOTE_MAX", len(RENDERED.encode()) - 1)
    before = commits(wiki_remote)
    assert due(app) == []
    for _ in range(2):
        tick(app)
    assert commits(wiki_remote) == before and wiki_remote.read(INDEX) == WIKI[INDEX]
    said = refusals(owner, wiki)
    assert len(said) == 1 and "too large" in said[0] and owner.get(f"{UI}/integrations/{wiki}").json()["health"] == "ok"
    monkeypatch.setattr(vault, "NOTE_MAX", 2 * 1024 * 1024)  # it fits again: written, without a change of settings
    tick(app)
    assert wiki_remote.read(INDEX) == RENDERED


def test_a_run_of_writes_is_one_commit_and_a_vault_that_keeps_changing_still_gets_its_index(app, owner, wiki, wiki_remote, make, monkeypatch):
    tick(app)
    monkeypatch.setattr(vault_index, "QUIET", timedelta(seconds=30))
    agent = make("curator", {wiki: "write"})

    def summarize(path: str, old: str, new: str) -> None:
        etag = agent.get(f"{API}/vaults/{wiki}/notes/{path}").json()["etag"]
        r = agent.patch(f"{API}/vaults/{wiki}/notes/{path}", json={"etag": etag, "edits": [{"old": old, "new": new}]})
        assert r.status_code == 200, r.text

    summarize(BASE, "summary: How often a thing happens in general.", "summary: How often it happens.")
    assert due(app) == [] and due(app, timedelta(seconds=31)) == [wiki]  # still for a tick: written
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):  # the index 7 minutes ago, that change 6, and more since
        for path, ago in ((INDEX, 7), (BASE, 6)):
            conn.execute("UPDATE item SET fetched_at = ? WHERE remote_key = ?", (store.now_iso(datetime.now(UTC) - timedelta(minutes=ago)), path))
    summarize(JOURNAL, "summary: Write decisions down before the outcome.", "summary: Write decisions down first.")
    assert due(app) == [wiki]  # not quiet, but the oldest change waits no longer


# --- writes refused ---------------------------------------------------------------------------------------------------------


def test_an_agents_write_to_a_generated_index_is_refused_and_yours_is_put_back(app, owner, wiki, wiki_remote, make):
    tick(app)
    agent = make("curator", {wiki: "write"})
    url = f"{API}/vaults/{wiki}/notes/{INDEX}"
    etag = agent.get(url).json()["etag"]
    for r in (agent.put(url, json={"body": "# Mine\n", "etag": etag}), agent.patch(url, json={"append": "- [[Base rates]]\n"}),
              agent.patch(url, json={"etag": etag, "edits": [{"old": "## concept", "new": "## Concepts"}]}),
              agent.put(f"{API}/vaults/{wiki}/notes/wiki/INDEX.md", json={"body": "# Mine\n"})):
        assert r.status_code == 403 and r.json()["error"]["code"] == "generated", r.text
        assert "frontmatter" in r.json()["error"]["message"] and "summary:" in r.json()["error"]["message"]
        assert len(r.content) < ERROR_MAX
    assert wiki_remote.read(INDEX) == RENDERED
    assert agent.get(f"{API}/vaults").json()["vaults"][0]["generated_indexes"] == [INDEX]
    # A trailing space, which the kind trims (as it NFC-normalizes) on a create: the same index, refused too.
    spaced = agent.put(f"{API}/vaults/{wiki}/notes/{quote(INDEX + ' ')}", json={"body": "# Mine\n"})
    assert spaced.status_code == 403 and spaced.json()["error"]["code"] == "generated", spaced.text
    for bad in (" ", " /x.md"):  # no path the kind writes: refused by it, as before, never a 500
        assert agent.put(f"{API}/vaults/{wiki}/notes/{quote(bad)}", json={"body": "# Mine\n"}).status_code == 422
        assert agent.patch(f"{API}/vaults/{wiki}/notes/{quote(bad)}", json={"append": "x"}).status_code in (404, 422)
    # Yours lands; the next render puts the index back as its notes say.
    mine = owner.put(f"{UI}/vaults/{wiki}/notes/{INDEX}", json={"body": "# Mine\n", "etag": etag})
    assert mine.status_code == 200 and wiki_remote.read(INDEX) == "# Mine\n"
    tick(app)
    assert wiki_remote.read(INDEX) == RENDERED


# --- summary in list_notes ------------------------------------------------------------------------------------------------


def test_list_notes_carries_each_notes_summary_as_one_line(app, owner, wiki, wiki_remote, make):
    wiki_remote.write("Wiki/Concepts/Long.md", note("Long", "concept", "x" * 400))
    wiki_remote.write("Wiki/Concepts/Folded.md", "---\ntitle: Folded\nsummary: >-\n  one\n  line\n---\n")
    sync(app, wiki)
    agent = make("reader", {wiki: "read"})
    found = {n["path"]: n["summary"] for n in agent.get(f"{API}/vaults/{wiki}/notes").json()["notes"]}
    assert found[BASE] == "How often a thing happens in general." and found["Wiki/Overview.md"] is None
    assert found["Wiki/Concepts/Folded.md"] == "one line" and len(found["Wiki/Concepts/Long.md"]) == 300
    assert found["Wiki/Concepts/Long.md"].endswith("…") and SECRET not in found


# --- lint ---------------------------------------------------------------------------------------------------------------


def rules(path: str, text: str, summary_paths=("Wiki/",)) -> list[str]:
    return [p["rule"] for p in lint.problems(path, text, {}, ["Wiki/"], summary_paths=summary_paths)]


def test_a_missing_summary_is_a_problem_only_where_the_vault_asks():
    assert "summary" not in rules(BASE, WIKI[BASE])
    assert "summary" in rules(BASE, note("Base rates", "concept"))
    assert "summary" not in rules(BASE, note("Base rates", "concept"), summary_paths=())
    assert "summary" not in rules(BASE, note("Base rates", "concept"), summary_paths=("Wiki/Models/",))
    multi = lint.problems(BASE, "---\ntitle: B\ntype: concept\nsummary: |\n  two\n  lines\n---\n", {}, ["Wiki/"], summary_paths=["Wiki/"])
    assert {"rule": "summary", "message": "frontmatter: summary must be one line of text"} in multi
    blank = lint.problems(BASE, "---\ntitle: B\ntype: concept\nsummary: '  '\n---\n", {}, ["Wiki/"], summary_paths=["Wiki/"])
    assert {"rule": "summary", "message": "frontmatter: no summary (one line on what the note says)"} in blank
    # Asked only of a note whose frontmatter reads and has a type, never of agents' instructions: the rest are their
    # frontmatter or type problem first, and a backfill (needs_summary) couldn't mend them by adding one line.
    for path, text in ((BASE, "Just text.\n"), (BASE, "---\ntitle: [x\n---\n"), (BASE, "---\ntitle: B\n---\n"),
                       (BASE, "---\ntitle: B\nmeta:\n  type: concept\n---\n"), ("Wiki/Concepts/AGENTS.md", note("Agents", "concept"))):
        assert "summary" not in rules(path, text), text


# A mixed set, each kind of note the backfill must or mustn't be offered: only those it can mend by one line.
MIXED = {
    "Wiki/Concepts/Sunk cost.md": note("Sunk cost", "concept"),  # no summary: asked
    "Wiki/Concepts/Empty.md": "---\ntitle: Empty\ntype: concept\nsummary:\n---\nText.\n",  # an empty one: asked
    "Wiki/Concepts/Two lines.md": "---\ntitle: Two\ntype: concept\nsummary: |\n  two\n  lines\n---\nText.\n",  # not one line: asked
    "Wiki/Concepts/Bare.md": "Just text.\n",  # no frontmatter
    "Wiki/Concepts/Broken.md": "---\ntitle: [unclosed\n---\nText.\n",  # YAML that doesn't read
    "Wiki/Concepts/Untyped.md": "---\ntitle: Untyped\n---\nText.\n",  # no type
    "Wiki/Concepts/Nested.md": "---\ntitle: Nested\nmeta:\n  type: concept\n---\nText.\n",  # a type, but not at the top
    "Wiki/Concepts/AGENTS.md": note("Agents", "concept"),  # agents' instructions
    "Wiki/Concepts/index.md": note("Concepts", "index"),  # a named index
    "Wiki/Runs/Run log.md": note("Run log", "log"),  # append-only
    BASE: WIKI[BASE],  # has one
    LOG: WIKI[LOG], "Wiki/Overview.md": WIKI["Wiki/Overview.md"],  # at the lint path's top
}
MIXED_CONFIG = CONFIG | {"append_only_paths": [LOG, "Wiki/Runs/"], "index_paths": [INDEX, "Wiki/Concepts/index.md"]}
ASKED = ["Wiki/Concepts/Empty.md", "Wiki/Concepts/Sunk cost.md", "Wiki/Concepts/Two lines.md"]


def test_needs_summary_lists_exactly_the_notes_the_lints_summary_rule_asks(owner, monkeypatch, make):
    texts = {INDEX: WIKI[INDEX]} | MIXED
    shape = vault_lint.check(index_of(texts), texts.get, ["Wiki/"], date(2026, 11, 10), (), MIXED_CONFIG["append_only_paths"],
                             MIXED_CONFIG["index_paths"], [INDEX], ["Wiki/"])
    assert sorted(p["path"] for p in shape if p["rule"] == "shape" and "summary" in [q["rule"] for q in p["problems"]]) == ASKED
    wiki = connect(owner, VaultRemote(monkeypatch, url=URL, notes=texts), name="Wiki", **MIXED_CONFIG)
    agent = make("curator", {wiki: "write"})
    url = f"{API}/vaults/{wiki}/notes"
    first = agent.get(url, params={"needs_summary": "true", "limit": 2}).json()
    assert first["total"] == 3 and len(first["notes"]) == 2 and "_frontmatter" not in first["notes"][0]
    rest = agent.get(url, params={"needs_summary": "true", "offset": first["next_offset"]}).json()
    assert sorted(n["path"] for n in first["notes"] + rest["notes"]) == ASKED and rest["next_offset"] is None  # paged like any list
    assert sorted(n["path"] for n in agent.tool("list_notes", vault_id=wiki, needs_summary=True)[1]["notes"]) == ASKED
    assert agent.get(url).json()["total"] > 3  # without it, every note


def test_an_agents_note_without_a_summary_is_told_on_its_write(app, owner, wiki, make):
    agent = make("curator", {wiki: "write"})
    wrote = agent.put(f"{API}/vaults/{wiki}/notes/Wiki/Concepts/Sunk cost.md", json={"body": note("Sunk cost", "concept")})
    assert wrote.status_code == 201 and "summary" in [p["rule"] for p in wrote.json()["lint"]]


def test_the_index_rules_are_off_for_a_generated_index_and_on_for_one_kept_by_hand():
    texts = {INDEX: "# Index\n- [[Gone note]]\n", BASE: WIKI[BASE], JOURNAL: WIKI[JOURNAL]}

    def found(generated, summary_paths=()):
        return sorted((p["rule"], p["path"]) for p in vault_lint.check(index_of(texts), texts.get, ["Wiki/"], date(2026, 11, 10), (), [LOG], [INDEX],
                                                                        generated, summary_paths) if p["rule"] in ("not_in_index", "index_entry_gone"))


    assert found([]) == [("index_entry_gone", INDEX), ("not_in_index", BASE), ("not_in_index", JOURNAL)]
    assert found([INDEX]) == []
    texts[BASE] = note("Base rates", "concept")  # no summary: the weekly lint asks for one
    shape = [p for p in vault_lint.check(index_of(texts), texts.get, ["Wiki/"], date(2026, 11, 10), (), [LOG], [INDEX], [INDEX], ["Wiki/"])
             if p["rule"] == "shape"]
    assert [(p["path"], [q["rule"] for q in p["problems"]]) for p in shape] == [(BASE, ["summary"])]
