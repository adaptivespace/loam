"""The vault lint (loam.vault_lint): each check on a made-up wiki, as plain functions of its index and its notes'
text, and over HTTP: `lint_inputs` serving what the caller may read, oldest first, capped, never a hidden note, the
ledger as its cursor, `finish_lint` checked against the run's audit, a review in Needs you, and lint jobs as yours. GitHub is a bare repository on disk (tests/fake_vault.py). Every note here
is made up."""

import hashlib
import time
import unicodedata
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

from fake_vault import VaultRemote
from test_integrations import sync
from test_mcp import Agent, bearer, run_as
from test_notes import connect
from loam import db, ingest, lint, mcp, notes, vault_lint
from loam.http import answer_size
from loam.integrations import vault

API, UI = "/api/v1", "/ui/api"
JOBS = f"{UI}/lint/jobs"
TODAY = date(2026, 11, 10)
RECENT = (datetime.now(UTC).date() - timedelta(days=10)).isoformat()  # never stale, whatever the clock says

INDEX, LOG = "Wiki/index.md", "Wiki/log.md"
RESULTING, BASE, JOURNAL = "Wiki/Concepts/Resulting.md", "Wiki/Concepts/Base rates.md", "Wiki/Models/Decision journal.md"
COST = "Wiki/Concepts/Opportunity cost.md"
DAILY = "Daily/2026-11-02.md"
APPEND_ONLY = ["Wiki/log.md"]
INDEXES = [INDEX]  # the vault's named index notes (index_paths)


def note(title: str, kind: str, related: list[str], updated: str = RECENT, extra: str = "", aliases: str = "") -> str:
    """A note as the wiki's rules want it: frontmatter, then its text, the notes it relates to linked in it."""
    return (f"---\ntitle: {title}\ntype: {kind}\n{aliases}created: 2026-01-05\nupdated: {updated}\ntags: [example]\n---\n# {title}\n"
            f"{extra or 'A made-up note.'}\n\nIt goes with " + " and ".join(f"[[{r}]]" for r in related) + ".\n")


# A clean wiki: every note in shape and in the index, each linked from another, a heading link by the page's rule and by
# Obsidian's, to a heading in a callout and one in a list item, and what isn't checked or isn't a link (a block, a file,
# an embed of nothing, code of every kind, comments of both kinds, the append-only log's links); an index entry in a
# table, its `|` escaped; a note only embedded (Opportunity cost, from the daily note outside the lint path).
CLEAN = {
    INDEX: "---\ntitle: Index\n---\n| Note | What |\n|---|---|\n| [[Resulting\\|Resulting]] | a concept |\n- [[Base rates]]\n- [[Decision journal]]\n"
           "- [[Opportunity cost]]\n",
    LOG: "# Log\n- Filed [[Resulting]]\n- Filed [[Since renamed]]\n",
    RESULTING: note("Resulting", "concept", ["Base rates", "Decision journal#Why keep one"],
                    extra="Judging a call by its outcome. See [[Decision journal#Decision journal#Why keep one]], [[Decision journal#^b1]],"
                          " [[Decision journal#Prompts]], [[Report.pdf]] and ![[Nowhere.png]].\n```\n[[Inside a fence]]\n```\n"
                          "Written `[[In code]]`, <!-- [[In a comment]] --> and %% an aside,\n[[In Obsidian's comment]] %%.\n\n    [[Indented code]]\n\n"
                          "| Why | [[Decision journal#Why keep one\\|why]] |\n|---|---|\n"),
    BASE: note("Base rates", "concept", ["Resulting", "Decision journal"]),
    JOURNAL: note("Decision journal", "mental-model", ["Resulting", "Base rates"],
                  extra="> [!note] Keep it short\n> ## Why keep one\n> To see the call, not the outcome. ^b1\n\n- ### Prompts\n- What did I know?"),
    COST: note("Opportunity cost", "concept", ["Resulting", "Base rates"]),
    DAILY: "# Monday\nRead about base rates and the [[Resulting]] note.\n![[Opportunity cost]]\n",
}


def index_of(texts: dict[str, str]) -> dict[str, dict]:
    """The wiki's index as notes.index makes it, from each note's item."""
    out = {}
    for path, text in texts.items():
        item = vault.note(path, hashlib.sha1(text.encode()).hexdigest(), text.encode(), datetime(2026, 11, 1, tzinfo=UTC), len(text))
        out[path] = notes._entry(path, item.title, item.data["frontmatter"], "2026-11-01T00:00:00.000Z", item.etag, False, False) | {
            "_links": item.data["links"], "_embeds": item.data["embeds"], "_across": []}
    return out


def found(texts: dict[str, str], sources=(), indexes=INDEXES) -> list[tuple[str, str, str]]:
    return [(p["rule"], p["path"], p["key"]) for p in vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, list(sources), APPEND_ONLY, indexes)]


def test_a_clean_wiki_has_no_problems():
    assert found(CLEAN) == []
    assert found(CLEAN, [{"vault_id": 1, "path": DAILY, "title": "Monday", "updated": "2026-11-02", "text": CLEAN[DAILY]}]) == []  # named, but not old


def edit(path: str, old: str, new: str) -> dict[str, str]:
    assert old in CLEAN[path]
    return CLEAN | {path: CLEAN[path].replace(old, new)}


SUNK = "Wiki/Concepts/Sunk cost.md"


@pytest.mark.parametrize("texts, problems", [
    (edit(BASE, "created: 2026-01-05", "created: someday"), [("shape", BASE, "")]),
    (edit(RESULTING, "Judging", "See [[Nowhere]]. Judging"), [("broken_link", RESULTING, "Nowhere")]),
    (edit(RESULTING, "Judging", "See [[Decision journal#Missing part]]. Judging"), [("broken_link", RESULTING, "Decision journal#Missing part")]),
    (edit(INDEX, "- [[Base rates]]", "- [[Base rates]]\n- [[Gone note]]"), [("index_entry_gone", INDEX, "Gone note")]),
    (edit(INDEX, "- [[Base rates]]\n", ""), [("not_in_index", BASE, "")]),
    # Only the index and the log name it: neither counts.
    (CLEAN | {SUNK: note("Sunk cost", "concept", ["Resulting", "Base rates"]), INDEX: CLEAN[INDEX] + "- [[Sunk cost]]\n", LOG: CLEAN[LOG] + "- Filed [[Sunk cost]]\n"},
     [("orphan", SUNK, "")]),
    # A link in a nested list item, indented 4, is a link: it saves the note.
    (CLEAN | {SUNK: note("Sunk cost", "concept", ["Resulting", "Base rates"]), INDEX: CLEAN[INDEX] + "- [[Sunk cost]]\n",
              DAILY: CLEAN[DAILY] + "\n- Reading\n\n    - [[Sunk cost]]\n"}, []),
    (edit(INDEX, "| [[Resulting\\|Resulting]] | a concept |\n", ""), [("not_in_index", RESULTING, "")]),
    (edit(RESULTING, "    [[Indented code]]", "    [[Indented code]]\nStill [[Nowhere]]."), [("broken_link", RESULTING, "Nowhere")]),
    (edit(RESULTING, "type: concept\n", "type: concept\naliases: [Decision-journals]\n"), [("duplicate", RESULTING, JOURNAL)]),
])
def test_each_check_finds_its_problem_and_only_it(texts, problems):
    assert found(texts) == problems


def test_a_link_or_an_index_entry_to_a_withheld_private_note_is_neither_broken_nor_gone():
    """A #private note left out of the lint is still a note its links reach, as in Obsidian and the generated
    index: no broken link, no entry gone, its links save a note from being an orphan; it's never named."""
    zebra = "Wiki/Concepts/Zebra clinic.md"
    texts = CLEAN | {RESULTING: CLEAN[RESULTING].replace("Judging", "See [[Zebra clinic]] and [[Zebra clinic#Floor]]. Judging"),
                     INDEX: CLEAN[INDEX] + "- [[Zebra clinic]]\n", SUNK: note("Sunk cost", "concept", ["Resulting", "Zebra clinic"]) + "\n",
                     }
    texts[INDEX] += "- [[Sunk cost]]\n"
    problems = vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, [], APPEND_ONLY, INDEXES,
                                withheld={zebra: ["Sunk cost", "Resulting"]})
    assert problems == [] and "Zebra" not in str(problems)  # Sunk cost: links a withheld note; linked from it
    without = vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, [], APPEND_ONLY, INDEXES)  # as it was judged
    assert {p["rule"] for p in without} == {"broken_link", "index_entry_gone", "orphan"}


def test_without_index_paths_there_are_no_index_rules():
    """The index is the vault's own convention: none named, none asked of, and a vault without one stays clean. The
    unnamed index at the lint path's top is a hub like a glossary: its links are links, a gone one an ordinary broken link."""
    assert found(edit(INDEX, "- [[Base rates]]\n", ""), indexes=()) == []
    assert found(edit(INDEX, "- [[Base rates]]", "- [[Base rates]]\n- [[Gone note]]"), indexes=()) == [("broken_link", INDEX, "Gone note")]
    assert found({p: t for p, t in CLEAN.items() if p != INDEX}, indexes=()) == []


CONCEPTS, MODELS = "Wiki/Concepts/index.md", "Wiki/Models/index.md"
PER_FOLDER = CLEAN | {
    INDEX: "# Index\n- [[Concepts/index]]\n- [[Models/index]]\n",  # lists the folders' indexes, none of the notes
    CONCEPTS: "# Concepts\n- [[Resulting]]\n- [[Base rates]]\n",  # no frontmatter, no type: a hub's not a typed note
    MODELS: "# Models\n- [[Decision journal]]\n",
}


def test_an_index_per_folder_asks_the_nearest_index_and_is_never_linted_as_a_note():
    """Each named index covers the typed notes below its folder; a note below two is asked of the nearest. Opportunity
    cost is in Concepts/, whose index misses it; the top index lists no note, and isn't asked about any."""
    assert found(PER_FOLDER, indexes=[INDEX, CONCEPTS, MODELS]) == [("not_in_index", COST, "")]
    [missing] = [p for p in vault_lint.check(index_of(PER_FOLDER), PER_FOLDER.get, ["Wiki/"], TODAY, (), APPEND_ONLY, [INDEX, CONCEPTS, MODELS])]
    assert missing["index"] == CONCEPTS
    gone = PER_FOLDER | {MODELS: PER_FOLDER[MODELS] + "- [[Gone model]]\n"}
    assert found(gone, indexes=[INDEX, CONCEPTS, MODELS]) == [("not_in_index", COST, ""), ("index_entry_gone", MODELS, "Gone model")]


def test_an_index_md_not_named_is_a_typed_note():
    """Concepts/index.md not named: a note in a folder like any other, linted for its shape, and an orphan, since only
    the top index (named) links to it. Concepts/ is then the top index's to list, which lists none of its notes."""
    problems = found(PER_FOLDER, indexes=[INDEX, MODELS])
    assert {(r, p) for r, p, _ in problems} == {("shape", CONCEPTS), ("orphan", CONCEPTS),
                                                ("not_in_index", RESULTING), ("not_in_index", BASE), ("not_in_index", COST)}


def test_a_note_long_unchanged_that_a_recent_source_names_is_a_stale_candidate():
    texts = edit(BASE, f"updated: {RECENT}", "updated: 2025-01-02")
    daily = {"vault_id": 1, "path": DAILY, "title": "Monday", "updated": "2026-11-02T08:00:00.000Z", "text": CLEAN[DAILY]}
    assert found(texts) == []  # no source names it: old alone is no candidate
    [stale] = vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, [daily, daily | {"path": "Daily/2026-11-03.md", "updated": "2026-11-03T08:00:00.000Z"}], APPEND_ONLY, INDEXES)
    assert (stale["rule"], stale["path"], stale["updated_on"], stale["named_by"]) == ("stale", BASE, "2025-01-02", 2)
    assert [s["path"] for s in stale["sources"]] == ["Daily/2026-11-03.md", DAILY] and "text" not in stale["sources"][0]  # newest first
    assert found(texts, [daily | {"text": "Nothing about it."}]) == []


def links(texts: dict[str, str], **more) -> list[dict]:
    return [p for p in vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, (), APPEND_ONLY, INDEXES, **more) if p["rule"] == "links"]


def test_a_note_whose_text_names_a_note_it_doesnt_link_is_a_links_candidate():
    """By title or alias, stemmed, in any case; never itself, a note it links already, a hub, nor a name in code or in a
    link's own words. One problem a note, its key empty: which notes it names is in `names`, never in what settles it."""
    said = lambda words: CLEAN | {BASE: CLEAN[BASE].replace("A made-up note.", words)}  # noqa: E731
    [found] = links(said("Ignoring base rates breeds resulting, as opportunity costs show; see the index."))
    assert (found["path"], found["key"], found["named"], found["sections"]) == (BASE, "", 1, [])
    assert found["names"] == [{"path": COST, "title": "Opportunity cost", "matched": "Opportunity cost"}]
    assert found["message"] == "Its text names 1 note it doesn't link: Opportunity cost"
    assert links(said("See the index, `Opportunity cost` and [[Resulting|the opportunity cost]].")) == []
    assert links(said("As [[Opportunity cost|opportunity costs]] show.")) == []
    aliased = said("Forgone values matter.") | {COST: CLEAN[COST].replace("type: concept\n", "type: concept\naliases: [Forgone value]\n")}
    assert [n["matched"] for n in links(aliased)[0]["names"]] == ["Forgone value"]


def test_a_person_is_named_by_full_name_only_and_a_withheld_or_hidden_note_never():
    ana = "Wiki/People/Ana Novak.md"
    texts = CLEAN | {ana: note("Ana Novak", "person", ["Resulting"]), RESULTING: CLEAN[RESULTING] + "Ana said so.\n"}
    assert links(texts) == []
    assert [n["path"] for n in links(texts | {RESULTING: texts[RESULTING] + "Ana Novak agrees.\n"})[0]["names"]] == [ana]
    hidden = {p: t for p, t in texts.items() if p != ana}  # left out of the index the caller sees: #private, or hidden
    assert links(hidden | {RESULTING: texts[RESULTING] + "Ana Novak agrees.\n"}, withheld={ana: []}) == []


def test_a_note_that_still_ends_with_its_closing_sections_is_a_links_candidate():
    old = CLEAN[BASE] + "\n### Related to\n- [[Resulting]]\n- Opportunity cost\n\n### Tags\n#example\n\n### Source\n- A made-up book\n"
    [found] = links(CLEAN | {BASE: old})
    assert (found["named"], found["names"], found["sections"]) == (0, [], ["Related to", "Tags", "Source"])  # what's under them isn't the text
    assert found["message"] == "It still ends with ### Related to, ### Tags, ### Source"
    both = links(CLEAN | {BASE: old.replace("A made-up note.", "See the opportunity cost.")})[0]["message"]
    assert both == "Its text names 1 note it doesn't link: Opportunity cost; it still ends with ### Related to, ### Tags, ### Source"
    # another section after them: no ending, so they're text like the rest, and the line naming Opportunity cost too
    assert [(p["named"], p["sections"]) for p in links(CLEAN | {BASE: old + "\n### Further reading\nMore.\n"})] == [(1, [])]
    assert links(CLEAN | {BASE: CLEAN[BASE].replace("# Base rates\n", "# Base rates\n### Tags\nA paragraph on tags.\n\n## More\n")}) == []


def test_your_note_in_a_base_kept_in_loam_is_never_a_links_candidate():
    """Linking in your text or removing your sections would change your lines, which an agent only adds to."""
    texts = CLEAN | {BASE: CLEAN[BASE].replace("A made-up note.", "See the opportunity cost.") + "\n### Related to\n- [[Resulting]]\n"}
    assert [p["path"] for p in links(texts)] == [BASE]
    assert links(texts, yours=frozenset({BASE})) == []


def test_a_link_to_a_name_two_notes_have_reaches_neither_and_says_which():
    texts = CLEAN | {"Wiki/Models/Resulting.md": note("Outcome bias", "mental-model", ["Base rates", "Decision journal"])}
    links = [p for p in vault_lint.check(index_of(texts), texts.get, ["Wiki/"], TODAY, append_only=APPEND_ONLY, index_paths=INDEXES) if p["rule"] == "broken_link"]
    assert {p["path"] for p in links} == {BASE, JOURNAL, COST} and "names 2 notes (Wiki/Concepts/Resulting.md, Wiki/Models/Resulting.md)" in links[0]["message"]


def test_heading_anchors_are_the_pages():
    assert vault_lint.slug("Café: the *why*, (again)") == "h-cafe-the-why-again" and vault_lint.slug("!!") == "h-section"
    assert vault_lint.anchors("# Notes\n## Notes\nSetext\n---\n### [[Target|Shown]] and [a link](https://x.test)\n```\n# Fenced\n```\n#Tag\n") == {
        "h-notes", "h-notes-2", "h-setext", "h-shown-and-a-link"}
    assert vault_lint.anchors("> [!tip]\n> > ## Quoted twice\n1. ## In a list\n- Item\n> Quoted setext\n> ===\n| [[A\\|B]] |\n") == {
        "h-quoted-twice", "h-in-a-list", "h-quoted-setext"}


def test_a_note_too_large_to_read_isnt_judged():
    texts = edit(BASE, "created: 2026-01-05", "created: someday")
    assert found(texts) == [("shape", BASE, "")]
    assert [(p["rule"], p["path"]) for p in vault_lint.check(index_of(texts), lambda p: None if p == BASE else texts[p], ["Wiki/"], TODAY, append_only=APPEND_ONLY, index_paths=INDEXES)] == []


# --- over HTTP: lint_inputs, the ledger and the jobs ----------------------------------------------------------------------

SECRET = "Wiki/Drafts/Resulting.md"  # hidden: its name would make every [[Resulting]] reach neither, were it seen
REMOTE = CLEAN | {
    SUNK: note("Sunk cost", "concept", ["Resulting", "Nowhere"]).replace("created: 2026-01-05", "created: someday"),  # in no index, linked only from the hidden draft
    SECRET: "---\ntitle: Resulting\ntype: concept\n---\nA private draft: [[Sunk cost]], [[Secret link]].\n",
}


@pytest.fixture
def remote(monkeypatch):
    return VaultRemote(monkeypatch, url="https://github.test/someone/wiki.git", notes=REMOTE)


@pytest.fixture
def wiki(owner, remote):
    return connect(owner, remote, name="Wiki", tags=("wiki",), hidden_paths=["Wiki/Drafts/"], lint_paths=["Wiki/"], append_only_paths=APPEND_ONLY,
                   index_paths=INDEXES)


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def agent(app, owner, name: str, grants: dict[int, str]) -> Agent:
    made = owner.post(f"{UI}/agents", json={"name": name, "scopes": ["write"], "vault_grants": [{"vault_id": v, "level": lv} for v, lv in grants.items()]})
    assert made.status_code == 201, made.text
    c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
    c.id = made.json()["id"]
    return c


@pytest.fixture
def curator(app, owner, wiki) -> Agent:
    return agent(app, owner, "curator", {wiki: "write"})


def job(owner, wiki, curator, **more) -> dict:
    r = owner.post(JOBS, json={"vault_id": wiki, "agent_id": curator.id} | more)
    assert r.status_code == 201, r.text
    return r.json()


def inputs(agent, wiki) -> dict:
    r = agent.get(f"{API}/vaults/{wiki}/lint/inputs")
    assert r.status_code == 200, r.text
    return r.json()


def set_level(owner, vault_id: int, level: str) -> None:
    config = owner.get(f"{UI}/integrations/{vault_id}").json()["config"]
    r = owner.patch(f"{UI}/integrations/{vault_id}", json={"config": config | {"level": level}, "code": owner.code()})
    assert r.status_code == 200, r.text


def test_a_lint_on_a_vault_above_its_agents_clearance_is_held_until_its_clearance_is_raised(owner, conn, wiki, curator):
    """A lint reads and writes the one vault, so its case is the clearance. The wiki raised to private, above
    the curator's (restricted): its grant reads nothing, so every problem is held, with the reason, where it was `403
    clearance`; nothing read or recorded, and Needs you names the vault. Its clearance raised with the code, they come."""
    job(owner, wiki, curator, cap=50)
    set_level(owner, wiki, "private")
    held = ingest.Held(wiki, "Wiki", ingest.CLEARANCE, "Wiki", "private", "restricted")
    got = inputs(curator, wiki)
    assert got["problems"] == [] and got["pending"] == 0
    assert got["held"] == [{"vault_id": wiki, "name": "Wiki", "problems": None, "reason": held.reason()}]
    assert held.reason() == "Wiki is private, above your clearance (restricted): your owner can raise your clearance to private, or lower Wiki to restricted"
    assert conn.execute("SELECT count(*) FROM lint").fetchone()[0] == 0
    assert owner.get(f"{UI}/ingest/review").json()["held"] == [
        {"kind": "lint", "job": "lint", "agent": "curator", "agent_id": curator.id, "vault_id": wiki, "name": "Wiki", "sources": None,
         "why": "clearance", "reading": False, "reason": held.reason("curator")}]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"clearance": "private", "code": owner.code()}).status_code == 200
    released = inputs(curator, wiki)
    assert released["held"] == [] and released["pending"] == len(released["problems"]) > 0
    assert owner.get(f"{UI}/ingest/review").json()["held"] == []


def test_lint_inputs_serves_the_problems_oldest_first_capped_and_nothing_hidden(app, owner, remote, wiki, curator):
    """Sunk cost: out of shape and a broken link (it links one note that exists), in no index, and an orphan (the hidden
    draft's link isn't the agent's to see). The hidden draft has a Resulting of its own, which would make every
    [[Resulting]] reach neither: it's never seen, so they don't."""
    made = job(owner, wiki, curator, cap=2)
    got = inputs(curator, wiki)
    assert got["job"] == {"id": made["id"], "vault_id": wiki, "cap": 2} and got["pending"] == 4
    assert [(p["rule"], p["path"], p["key"]) for p in got["problems"]] == [("shape", SUNK, ""), ("broken_link", SUNK, "Nowhere")]
    shape, broken = got["problems"]
    assert (shape["title"], shape["type"], len(shape["sha"]), [p["rule"] for p in shape["problems"]]) == ("Sunk cost", "concept", 40, ["dates"])
    assert (broken["target"], broken["heading"], broken["sha"]) == ("Nowhere", None, shape["sha"])
    assert inputs(curator, wiki) == got  # the same commits, the same answer
    owner.put(f"{JOBS}/{made['id']}", json={"vault_id": wiki, "agent_id": curator.id, "cap": 50})
    every = inputs(curator, wiki)
    assert [p["rule"] for p in every["problems"]] == ["shape", "broken_link", "not_in_index", "orphan"]
    assert "Drafts" not in str(every) and "Secret link" not in str(every)
    time.sleep(1.1)  # a later commit time than the first sync's
    remote.write("Wiki/Concepts/Loss aversion.md", note("Loss aversion", "concept", ["Resulting", "Base rates"]))
    sync(app, wiki)
    assert inputs(curator, wiki)["problems"][-1]["path"] == "Wiki/Concepts/Loss aversion.md"  # changed last, so asked last

def test_a_new_broken_link_is_served_before_older_notes_candidates(app, owner, remote, wiki, curator):
    """Candidates come after every finding: an older note's `links` candidate waits behind a broken link in a newer note,
    whatever the cap. Sunk cost's four findings are older still, so a cap of five holds the broken link and no candidate."""
    job(owner, wiki, curator, cap=5)
    remote.write(BASE, REMOTE[BASE].replace("A made-up note.", "Weigh the opportunity cost."))  # a `links` candidate
    sync(app, wiki)
    time.sleep(1.1)  # a later commit time than the candidate's
    remote.write(COST, REMOTE[COST].replace("A made-up note.", "See [[Nowhere else]]."))
    sync(app, wiki)
    got = inputs(curator, wiki)
    assert got["pending"] == 6
    assert [(p["rule"], p["path"]) for p in got["problems"]] == [
        ("shape", SUNK), ("broken_link", SUNK), ("not_in_index", SUNK), ("orphan", SUNK), ("broken_link", COST)]


def test_lint_inputs_never_takes_a_link_to_a_private_note_for_broken(app, owner, remote, wiki, curator):
    """Over HTTP: a typed note linking to a #private note, and a hand-made index entry for it, are fine; the
    curator (restricted) is never handed the note, and its get_note says the link is `withheld`."""
    job(owner, wiki, curator, cap=50)
    before = inputs(curator, wiki)["problems"]
    remote.write("Wiki/Concepts/Zebra clinic.md", note("Zebra clinic", "concept", ["Resulting", "Base rates"]) + "#private\n")
    remote.write(RESULTING, REMOTE[RESULTING].replace("Judging", "See [[Zebra clinic]]. Judging"))
    remote.write(INDEX, REMOTE[INDEX] + "- [[Zebra clinic]]\n")
    sync(app, wiki)
    after = inputs(curator, wiki)["problems"]
    assert "Zebra" not in str(after)
    assert {(p["rule"], p["path"], p["key"]) for p in after} == {(p["rule"], p["path"], p["key"]) for p in before}
    links = curator.get(f"{API}/vaults/{wiki}/notes/{RESULTING}").json()["links"]
    assert {"target": "Zebra clinic", "path": None, "withheld": True} in links


def settle(conn, job_id: int, agent_id: int, wiki: int, problems: list[dict]) -> None:
    """The ledger as finish_lint writes it, for problems a run reported."""
    with db.write(conn):
        conn.executemany("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, key, outcome, at) VALUES (?, 1, ?, ?, ?, ?, ?, ?, 'skipped', 'x')",
                         [(job_id, agent_id, wiki, p["path"], p["sha"], p["rule"], p["key"]) for p in problems])


def test_a_batch_holds_as_many_problems_as_fit_the_budget_and_the_rest_come_once_those_are_reported(owner, wiki, curator, conn, monkeypatch):
    """The cap is a batch's most, the budget the other limit; what doesn't fit waits, counted in `pending`, and
    comes first once the problems before it are reported."""
    made = job(owner, wiki, curator, cap=50)
    every = inputs(curator, wiki)["problems"]
    most = answer_size({"job": {"id": made["id"], "vault_id": wiki, "cap": 50}, "pending": len(every), "problems": every[:2]})
    monkeypatch.setattr(vault_lint, "ANSWER_MAX", most)
    served, calls = [], 0
    while (got := inputs(curator, wiki))["problems"]:
        assert answer_size(got) <= most and got["pending"] == len(every) - len(served) and len(got["problems"]) < len(every)
        served, calls = served + got["problems"], calls + 1
        settle(conn, made["id"], curator.id, wiki, got["problems"])
    assert served == every and calls >= 2


def test_a_problem_too_large_to_send_alone_comes_by_what_names_it_and_its_review_lets_the_next_come(app, owner, orchestrator, wiki, curator, monkeypatch):
    """A title near a frontmatter's 64 KB can't be sent, and mustn't hold up the problems behind it: it comes alone
    with what finish_lint takes back, `truncated`; reported for review as it came, the next problem comes."""
    made = job(owner, wiki, curator)
    every = inputs(curator, wiki)["problems"]
    monkeypatch.setattr(vault_lint, "ANSWER_MAX", 400)
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run, wiki)
    [first] = got["problems"]
    assert first == {k: every[0][k] for k in ("path", "sha", "updated", "rule", "key")} | {"truncated": True} and answer_size(got) <= 400
    sent = {k: first[k] for k in ("path", "sha", "rule", "key")} | {"outcome": "review", "reason": "too large to read"}
    done = run.post(f"{API}/lint/{made['id']}", json={"problems": [sent]})
    assert done.status_code == 200, done.text
    assert {k: done.json()["ledger"][0][k] for k in ("path", "sha", "rule", "key", "outcome")} == {k: sent[k] for k in ("path", "sha", "rule", "key", "outcome")}
    assert (inputs(run, wiki)["problems"][0]["rule"], inputs(run, wiki)["pending"]) == (every[1]["rule"], len(every) - 1)


def test_a_problem_settled_against_a_blob_isnt_served_again_until_the_note_changes(app, owner, remote, wiki, curator, conn):
    """finish_lint (the next slice) writes the ledger; here it's written as it would."""
    made = job(owner, wiki, curator)
    settled = inputs(curator, wiki)["problems"][0]
    with db.write(conn):
        conn.execute("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, key, outcome, at) VALUES (?, 1, ?, ?, ?, ?, ?, ?, 'review', 'x')",
                     (made["id"], curator.id, wiki, settled["path"], settled["sha"], settled["rule"], settled["key"]))
    after = inputs(curator, wiki)
    assert after["pending"] == 3 and (settled["rule"], settled["key"]) not in [(p["rule"], p["key"]) for p in after["problems"]]
    remote.write(SUNK, REMOTE[SUNK].replace("A made-up note.", "Edited on the laptop."))
    sync(app, wiki)
    again = inputs(curator, wiki)["problems"][0]
    assert (again["rule"], again["key"]) == (settled["rule"], settled["key"]) and again["sha"] != settled["sha"]


def test_a_vault_without_a_grant_or_a_job_of_the_callers_is_404(app, owner, monkeypatch, remote, wiki, curator):
    job(owner, wiki, curator)
    other_remote = VaultRemote(monkeypatch, url="https://github.test/someone/other.git", env="TEST_OTHER_TOKEN", alongside=remote, notes={"A.md": "a\n"})
    other = connect(owner, other_remote, name="Other", tags=("other",))
    stranger = agent(app, owner, "stranger", {other: "read"})  # the notes scope, but no grant on the wiki
    assert stranger.get(f"{API}/vaults/{wiki}/lint/inputs").status_code == 404
    reader = agent(app, owner, "reader", {wiki: "read"})  # a grant, but the job is the curator's
    assert reader.get(f"{API}/vaults/{wiki}/lint/inputs").status_code == 404
    assert curator.get(f"{API}/vaults/999/lint/inputs").status_code == 404
    assert curator.get(f"{API}/lint/jobs").status_code in (403, 404)  # jobs are yours: /ui/api only
    plain = bearer(app, owner.post(f"{UI}/agents/{owner.post(f'{UI}/agents', json={'name': 'plain', 'scopes': ['write']}).json()['id']}/tokens").json()["token"])
    assert plain.get(f"{API}/vaults/{wiki}/lint/inputs").json()["error"]["code"] == "scope"


def test_a_grant_revoked_after_the_job_was_saved_is_404(app, owner, monkeypatch, remote, wiki, curator):
    """The curator keeps the notes scope through another vault's grant, so the 404 is the wiki's own grant gone."""
    other = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/other.git", env="TEST_OTHER_TOKEN", alongside=remote,
                                       notes={"A.md": "a\n"}), name="Other", tags=("other",))
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": wiki, "level": "write"}, {"vault_id": other, "level": "read"}]}).status_code == 200
    job(owner, wiki, curator)
    inputs(curator, wiki)
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": other, "level": "read"}]}).status_code == 200
    assert curator.get(f"{API}/vaults/{wiki}/lint/inputs").status_code == 404


def test_a_meeting_is_a_source_of_the_vault_its_tags_file_it_in(app, owner, monkeypatch, remote, wiki, curator):
    """Meetings has no tag: a meeting tagged #wiki files into the wiki, though the job's target is another vault, so it
    names a stale note there; one tagged #other doesn't."""
    remote.write(BASE, REMOTE[BASE].replace(f"updated: {RECENT}", "updated: 2020-01-02"))
    sync(app, wiki)
    other = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/other.git", env="TEST_OTHER_TOKEN", alongside=remote,
                                       notes={"A.md": "a\n"}), name="Other", tags=("other",))
    meeting = "---\ntype: meeting\ntags: [{}]\n---\n# Planning\nWe argued about base rates.\n"
    meetings = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/meetings.git", env="TEST_MEETINGS_TOKEN", alongside=remote,
                                          notes={"Transcripts/Wiki.md": meeting.format("wiki"), "Transcripts/Other.md": meeting.format("other")}),
                       name="Meetings", tags=())
    grants = [{"vault_id": v, "level": "read"} for v in (other, meetings)]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": wiki, "level": "write"}, *grants]}).status_code == 200
    job(owner, wiki, curator)
    assert owner.post(f"{UI}/ingest/jobs", json={"name": "meetings", "agent_id": curator.id,
                                                  "sources": [{"vault_id": meetings, "patterns": ["Transcripts/**"], "target_vault_id": other}]}).status_code == 201
    [stale] = [p for p in inputs(curator, wiki)["problems"] if p["rule"] == "stale"]
    assert [(s["vault_id"], s["path"]) for s in stale["sources"]] == [(meetings, "Transcripts/Wiki.md")]


def test_a_source_in_a_vault_above_the_linted_ones_level_is_no_stale_notes_source_and_raises_no_run(app, owner, orchestrator, conn, monkeypatch,
                                                                                                      remote, wiki, curator):
    """A meeting in a private vault, tagged for the restricted wiki, is held by the ingest (it can never be
    filed there), so the lint doesn't read it for a stale note either: reading it would raise the run above the vault it
    fixes. Meetings lowered to the wiki's level, it's a source again."""
    remote.write(BASE, REMOTE[BASE].replace(f"updated: {RECENT}", "updated: 2020-01-02"))
    sync(app, wiki)
    meeting = "---\ntype: meeting\ntags: [wiki]\n---\n# Planning\nWe argued about base rates.\n"
    meetings = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/meetings.git", env="TEST_MEETINGS_TOKEN", alongside=remote,
                                          notes={"Transcripts/Wiki.md": meeting}), name="Meetings", tags=(), level="private")
    grants = [{"vault_id": wiki, "level": "write"}, {"vault_id": meetings, "level": "read"}]
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"clearance": "private", "code": owner.code(), "vault_grants": grants}).status_code == 200
    job(owner, wiki, curator)
    assert owner.post(f"{UI}/ingest/jobs", json={"name": "meetings", "agent_id": curator.id,
                                                  "sources": [{"vault_id": meetings, "patterns": ["Transcripts/**"], "target_vault_id": wiki}]}).status_code == 201
    run = run_as(app, owner, orchestrator, curator)
    assert "stale" not in [p["rule"] for p in inputs(run, wiki)["problems"]]
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 1  # the wiki's: restricted
    set_level(owner, meetings, "restricted")
    [stale] = [p for p in inputs(curator, wiki)["problems"] if p["rule"] == "stale"]
    assert [(s["vault_id"], s["path"]) for s in stale["sources"]] == [(meetings, "Transcripts/Wiki.md")]


def test_a_stale_candidate_comes_from_an_ingest_jobs_recent_sources(owner, remote, wiki, curator):
    """The daily note names base rates, whose frontmatter says it was last updated long ago; the note is in an ingest
    job's sources filed into this vault, changed today."""
    remote.write(BASE, REMOTE[BASE].replace(f"updated: {RECENT}", "updated: 2020-01-02"))
    sync(owner.app, wiki)
    job(owner, wiki, curator)
    assert "stale" not in [p["rule"] for p in inputs(curator, wiki)["problems"]]  # no ingest job: no sources
    assert owner.post(f"{UI}/ingest/jobs", json={"name": "daily", "agent_id": curator.id, "sources": [{"vault_id": wiki, "patterns": ["Daily/**"], "target_vault_id": wiki}]}).status_code == 201
    [stale] = [p for p in inputs(curator, wiki)["problems"] if p["rule"] == "stale"]
    assert (stale["path"], stale["updated_on"], [s["path"] for s in stale["sources"]]) == (BASE, "2020-01-02", [DAILY])


def test_lint_jobs_are_yours_one_a_vault_run_by_an_agent_with_a_grant(app, owner, wiki, curator, conn):
    made = job(owner, wiki, curator)
    assert (made["vault_id"], made["agent_id"], made["cap"]) == (wiki, curator.id, 20)
    assert owner.get(JOBS).json()["jobs"] == [made]
    assert owner.post(JOBS, json={"vault_id": wiki, "agent_id": curator.id}).status_code == 409
    stranger = agent(app, owner, "stranger", {})
    for bad in ({"vault_id": 999, "agent_id": curator.id}, {"vault_id": wiki, "agent_id": stranger.id}, {"vault_id": wiki, "agent_id": 999},
                {"vault_id": wiki, "agent_id": curator.id, "cap": 0}, {"vault_id": wiki, "agent_id": curator.id, "cap": 101}):
        assert owner.put(f"{JOBS}/{made['id']}", json=bad).status_code == 422, bad
    with db.write(conn):
        conn.execute("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, outcome, at) VALUES (?, 1, 1, ?, 'p', 's', 'orphan', 'skipped', 'x')", (made["id"], wiki))
    assert owner.delete(f"{JOBS}/{made['id']}").status_code == 204 and owner.get(JOBS).json()["jobs"] == []
    assert conn.execute("SELECT count(*) FROM lint").fetchone()[0] == 0  # its ledger with it
    assert owner.delete(f"{JOBS}/{made['id']}").status_code == 404
    assert job(owner, wiki, curator)["id"] > made["id"]  # a new id, never the old one


def test_the_lint_inputs_tool_is_the_route(owner, wiki, curator):
    job(owner, wiki, curator)
    assert "lint_inputs" in curator.names()
    failed, got = curator.tool("lint_inputs", vault_id=wiki)
    assert not failed and got == inputs(curator, wiki)


def test_index_paths_are_notes_and_an_agents_write_to_one_isnt_linted(owner, wiki, curator):
    """A named index is a hub wherever it sits: an agent's write to one in a subfolder isn't linted as a typed note."""
    with pytest.raises(ValueError, match="ending .md"):
        vault.VaultConfig(url="https://github.test/someone/wiki.git", index_paths=["Wiki/"])
    assert vault.VaultConfig(url="https://github.test/someone/wiki.git", index_paths=[" Wiki/index.md ", "Wiki/index.md"]).index_paths == ["Wiki/index.md"]
    url = f"{API}/vaults/{wiki}/notes/{CONCEPTS}"
    assert curator.put(url, json={"body": "# Concepts\n"}).json()["error"]["code"] == "lint"  # not named yet: a typed note, refused
    config = owner.get(f"{UI}/integrations/{wiki}").json()["config"]
    assert owner.patch(f"{UI}/integrations/{wiki}", json={"code": owner.code(), "config": config | {"index_paths": [INDEX, CONCEPTS]}}).status_code == 200
    wrote = curator.put(url, json={"body": "# Concepts\n"})
    assert wrote.status_code == 201 and "lint" not in wrote.json()
    # The very note, in any case and Unicode form, never a note inside a folder of that name: the write lint and the
    # vault lint agree.
    inside = f"{CONCEPTS}/x.md"
    refused = curator.put(f"{API}/vaults/{wiki}/notes/{inside}", json={"body": "# Inside\n"})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "lint"
    assert lint.named_index("wiki/concepts/INDEX.md", [CONCEPTS]) and not lint.named_index(inside, [CONCEPTS])
    assert lint.named_index(unicodedata.normalize("NFD", "Wiki/Café/index.md"), ["Wiki/Café/index.md"])
    texts = PER_FOLDER | {inside: "# Inside\n"}
    assert ("shape", inside, "") in found(texts, indexes=[INDEX, CONCEPTS, MODELS])


# --- finish_lint and Needs you (the second slice) ----------------------------------------------------------------------


@pytest.fixture
def orchestrator(app, owner):
    return bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])


def problem(got: dict, rule: str) -> dict:
    return next(p for p in got["problems"] if p["rule"] == rule)


def handled(p: dict, outcome: str, **more) -> dict:
    return {"path": p["path"], "sha": p["sha"], "rule": p["rule"], "key": p["key"], "outcome": outcome} | more


def test_finish_lint_refuses_a_note_the_run_didnt_commit_and_an_identical_report_changes_nothing(app, owner, orchestrator, wiki, curator, conn):
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    shape = problem(inputs(run, wiki), "shape")
    fix = handled(shape, "fixed", notes=[{"vault_id": wiki, "path": SUNK, "changed": "Linked a second related note."}])
    refused = run.post(f"{API}/lint/{made['id']}", json={"problems": [fix]})
    assert refused.status_code == 422 and "made no commit" in refused.json()["error"]["message"]
    wrote = run.put(f"{API}/vaults/{wiki}/notes/{SUNK}", json={"body": note("Sunk cost", "concept", ["Resulting", "Base rates"]), "etag": shape["sha"]})
    assert wrote.status_code == 200, wrote.text
    done = run.post(f"{API}/lint/{made['id']}", json={"problems": [fix]})
    assert done.status_code == 200, done.text
    [row] = done.json()["ledger"]
    assert (row["outcome"], row["rule"], row["sha"], row["run_id"], row["notes"][0]["changed"]) == ("fixed", "shape", shape["sha"], run.run_id, "Linked a second related note.")
    assert row["notes"][0]["commit"] == conn.execute("SELECT commit_sha FROM note_log WHERE run_id = ?", (run.run_id,)).fetchone()[0]  # its audit's
    assert run.post(f"{API}/lint/{made['id']}", json={"problems": [fix]}).json()["ledger"] == [row]  # the same report: nothing new
    assert "shape" not in [p["rule"] for p in inputs(run, wiki)["problems"]]


@pytest.mark.parametrize("change, why", [
    ({"outcome": "review"}, "a review needs its reason"),
    ({"outcome": "fixed"}, "a fix names the notes"),
    ({"path": DAILY}, "no such note this job lints"),
    ({"path": SECRET}, "no such note this job lints"),  # hidden: as if it weren't there
])
def test_a_report_is_checked_whole_before_anything_is_kept(app, owner, orchestrator, wiki, curator, conn, change, why):
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    orphan = problem(inputs(run, wiki), "orphan")
    r = run.post(f"{API}/lint/{made['id']}", json={"problems": [handled(orphan, "skipped"), handled(orphan, "skipped") | change]})
    assert r.status_code == 422 and why in r.json()["error"]["message"], r.text
    assert conn.execute("SELECT count(*) FROM lint").fetchone()[0] == 0


def test_only_the_jobs_agent_reports_and_only_from_a_run(app, owner, orchestrator, wiki, curator):
    made = job(owner, wiki, curator)
    orphan = problem(inputs(curator, wiki), "orphan")
    body = {"problems": [handled(orphan, "skipped")]}
    assert curator.post(f"{API}/lint/{made['id']}", json=body).json()["error"]["code"] == "run_only"
    reader = agent(app, owner, "reader", {wiki: "write"})
    assert run_as(app, owner, orchestrator, reader).post(f"{API}/lint/{made['id']}", json=body).status_code == 404
    assert run_as(app, owner, orchestrator, curator).post(f"{API}/lint/999", json=body).status_code == 404


def test_a_reported_problem_isnt_served_again_until_its_note_changes(app, owner, orchestrator, remote, wiki, curator):
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    orphan = problem(inputs(run, wiki), "orphan")
    assert run.post(f"{API}/lint/{made['id']}", json={"problems": [handled(orphan, "skipped")]}).status_code == 200
    assert "orphan" not in [p["rule"] for p in inputs(run, wiki)["problems"]]
    remote.write(SUNK, REMOTE[SUNK].replace("A made-up note.", "Edited on the laptop."))
    sync(app, wiki)
    again = problem(inputs(run, wiki), "orphan")
    assert again["sha"] != orphan["sha"]


def test_a_links_candidate_judged_fine_comes_again_only_once_its_note_changes(app, owner, orchestrator, remote, wiki, curator):
    made = job(owner, wiki, curator, cap=50)
    remote.write(BASE, REMOTE[BASE].replace("A made-up note.", "Weigh the opportunity cost."))
    sync(app, wiki)
    run = run_as(app, owner, orchestrator, curator)
    asked = problem(inputs(run, wiki), "links")
    assert (asked["path"], asked["key"], [n["title"] for n in asked["names"]]) == (BASE, "", ["Opportunity cost"])
    assert run.post(f"{API}/lint/{made['id']}", json={"problems": [handled(asked, "skipped")]}).status_code == 200
    assert "links" not in [p["rule"] for p in inputs(run, wiki)["problems"]]
    remote.write(BASE, REMOTE[BASE].replace("A made-up note.", "Weigh the opportunity cost, always."))
    sync(app, wiki)
    assert problem(inputs(run, wiki), "links")["sha"] != asked["sha"]


def test_a_review_waits_in_needs_you_beside_the_ingests_until_filed_or_dismissed(app, owner, orchestrator, wiki, curator, conn):
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run, wiki)
    orphan, broken = problem(got, "orphan"), problem(got, "broken_link")
    report = [handled(orphan, "review", reason="No obvious home: merge it into Resulting?"), handled(broken, "review", reason="Which note was meant?")]
    assert run.post(f"{API}/lint/{made['id']}", json={"problems": report}).status_code == 200
    ingest_job = owner.post(f"{UI}/ingest/jobs", json={"name": "daily", "agent_id": curator.id, "sources": [{"vault_id": wiki, "patterns": ["Daily/**"], "target_vault_id": wiki}]}).json()
    with db.write(conn):  # a source the ingest's run couldn't place, as finish_ingest records one; its id no lint row has
        conn.execute("INSERT INTO ingest (id, job_id, run_id, agent_id, vault_id, path, sha, outcome, reason, at) VALUES (50, ?, ?, ?, ?, ?, ?, 'review', 'Work or home?', ?)",
                     (ingest_job["id"], run.run_id, curator.id, wiki, DAILY, "0" * 40, "2999-01-01T00:00:00.000Z"))
    waiting = owner.get(f"{UI}/ingest/review").json()["review"]
    assert [(r["kind"], r["path"]) for r in waiting] == [("lint", SUNK), ("lint", SUNK), ("source", DAILY)]  # oldest first
    first = waiting[0]
    assert (first["agent"], first["job"], first["rule"], first["reason"], first["vault_id"]) == ("curator", "lint", "orphan", "No obvious home: merge it into Resulting?", wiki)
    # Which ledger is always said: a page that doesn't say is refused, never sent to the ingest's row of that id.
    assert owner.post(f"{UI}/ingest/review/{first['id']}", json={"outcome": "dismissed"}).status_code == 422
    assert owner.post(f"{UI}/ingest/review/50", json={"outcome": "dismissed", "kind": "lint"}).status_code == 404
    assert owner.post(f"{UI}/ingest/review/{first['id']}", json={"outcome": "dismissed", "kind": "lint"}).json()["outcome"] == "dismissed"
    filed = owner.post(f"{UI}/ingest/review/{waiting[1]['id']}", json={"outcome": "filed", "kind": "lint"}).json()
    assert (filed["outcome"], filed["resolved_at"] is not None) == ("filed", True)
    assert owner.post(f"{UI}/ingest/review/{first['id']}", json={"outcome": "filed", "kind": "lint"}).json()["error"]["code"] == "not_review"
    assert [r["kind"] for r in owner.get(f"{UI}/ingest/review").json()["review"]] == ["source"]  # the ingest's stays
    assert "orphan" not in [p["rule"] for p in inputs(run, wiki)["problems"]]  # resolved, still settled: its note hasn't changed
    assert curator.get(f"{API}/ingest/review").status_code in (403, 404)  # yours alone: /ui/api only


def test_the_finish_lint_tool_is_the_route(app, owner, orchestrator, remote, wiki, curator):
    made = job(owner, wiki, curator, cap=50)
    remote.write(BASE, REMOTE[BASE].replace("A made-up note.", "Weigh the opportunity cost."))
    sync(app, wiki)
    run = run_as(app, owner, orchestrator, curator)
    assert {"lint_inputs", "finish_lint"} <= run.names()
    got = run.tool("lint_inputs", vault_id=wiki)[1]
    assert mcp.LINTED["properties"]["rule"]["enum"] == list(vault_lint.RULES)  # every rule the route takes, the tool offers
    report = [handled(problem(got, rule), "skipped") for rule in ("orphan", "links")]
    failed, done = run.tool("finish_lint", job_id=made["id"], problems=report)
    assert not failed and [(r["rule"], r["outcome"]) for r in done["ledger"]] == [("orphan", "skipped"), ("links", "skipped")]


def test_a_fix_names_notes_in_the_jobs_own_vault(app, owner, monkeypatch, orchestrator, remote, wiki, curator):
    """A note the run committed in another vault doesn't fix a problem in this one."""
    other = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/other.git", env="TEST_OTHER_TOKEN", alongside=remote,
                                       notes={"A.md": "a\n"}), name="Other", tags=("other",))
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": wiki, "level": "write"}, {"vault_id": other, "level": "write"}]}).status_code == 200
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    orphan = problem(inputs(run, wiki), "orphan")
    assert run.put(f"{API}/vaults/{other}/notes/B.md", json={"body": "Links [[Sunk cost]], elsewhere.\n"}).status_code == 201
    r = run.post(f"{API}/lint/{made['id']}", json={"problems": [handled(orphan, "fixed", notes=[{"vault_id": other, "path": "B.md"}])]})
    assert r.status_code == 422 and "not in this job's vault" in r.json()["error"]["message"]


def test_a_named_index_outside_the_lint_paths_is_served_and_its_problem_can_be_reported(app, owner, orchestrator, wiki, curator):
    """A named index is linted wherever it is, so finish_lint takes a report on it too: lint_inputs and finish_lint agree
    on which notes the job lints (_linted)."""
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    assert run.put(f"{API}/vaults/{wiki}/notes/Home.md", json={"body": "# Home\n\n- [[Gone note]]\n"}).status_code == 201
    config = owner.get(f"{UI}/integrations/{wiki}").json()["config"]
    assert owner.patch(f"{UI}/integrations/{wiki}", json={"code": owner.code(), "config": config | {"index_paths": [INDEX, "Home.md"]}}).status_code == 200
    gone = next(p for p in inputs(run, wiki)["problems"] if p["path"] == "Home.md")
    assert gone["rule"] == "index_entry_gone" and gone["key"] == "Gone note"
    done = run.post(f"{API}/lint/{made['id']}", json={"problems": [handled(gone, "skipped")]})
    assert done.status_code == 200, done.text
    assert not [p for p in inputs(run, wiki)["problems"] if p["path"] == "Home.md"]


def test_a_run_reports_with_a_vault_grant_alone_and_not_once_the_grant_is_gone(app, owner, monkeypatch, orchestrator, remote, wiki):
    """finish_lint asks the notes scope (any vault grant), not loam's write: this agent only reads goals. The job's vault's
    own grant then decides, on the run's every call, so a grant revoked mid-run is a 404."""
    other = connect(owner, VaultRemote(monkeypatch, url="https://github.test/someone/other.git", env="TEST_OTHER_TOKEN", alongside=remote,
                                       notes={"A.md": "a\n"}), name="Other", tags=("other",))
    made = owner.post(f"{UI}/agents", json={"name": "curator", "scopes": ["read"], "vault_grants": [{"vault_id": wiki, "level": "write"}, {"vault_id": other, "level": "read"}]})
    assert made.status_code == 201, made.text
    curator = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
    curator.id = made.json()["id"]
    lint_job = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run, wiki)
    done = run.post(f"{API}/lint/{lint_job['id']}", json={"problems": [handled(problem(got, "orphan"), "skipped")]})
    assert done.status_code == 200, done.text
    assert owner.patch(f"{UI}/agents/{curator.id}", json={"vault_grants": [{"vault_id": other, "level": "read"}]}).status_code == 200
    assert run.post(f"{API}/lint/{lint_job['id']}", json={"problems": [handled(problem(got, "broken_link"), "skipped")]}).status_code == 404


# --- what came of it: a pass in Knowledge's changelog, a line in the briefing (the third slice) -------------------------

CHANGELOG = f"{UI}/ingest/changelog"


def put(client, wiki: int, path: str, body: str, api: str = API) -> None:
    """The note's new text, against its version now: a run's write is in its audit, yours is a commit of loam's."""
    now = client.get(f"{api}/vaults/{wiki}/notes/{path}").json()
    r = client.put(f"{api}/vaults/{wiki}/notes/{path}", json={"body": body, "etag": now["etag"]})
    assert r.status_code == 200, r.text


def test_a_lint_pass_is_one_entry_in_the_changelog_its_commits_in_it(app, owner, orchestrator, wiki, curator, conn):
    """A run mends Sunk cost twice (two commits) for two problems, lists it in the index for a third and asks you about the
    fourth, naming Sunk cost there too; it also touches a note no problem names. The changelog has the pass once: its
    counts, each note once with the rules of the problems fixed there (not the one it asked about), its sentences (the
    same one once) and the run's last commit; the question as text. The run's commits to the notes it reported are the
    pass's; the one to the note it didn't report stays a row of its own, as does your edit after it."""
    made = job(owner, wiki, curator)
    run = run_as(app, owner, orchestrator, curator)
    got = inputs(run, wiki)
    shape, broken, listed, orphan = (problem(got, r) for r in ("shape", "broken_link", "not_in_index", "orphan"))
    put(run, wiki, SUNK, note("Sunk cost", "concept", ["Resulting", "Base rates"]))
    put(run, wiki, SUNK, note("Sunk cost", "concept", ["Resulting", "Base rates"], extra="Money spent is spent."))
    put(run, wiki, INDEX, CLEAN[INDEX] + "- [[Sunk cost]]\n")
    put(run, wiki, BASE, CLEAN[BASE] + "Touched outside the report.\n")
    mended = "Links Base rates in place of a note never made."
    report = [handled(shape, "fixed", notes=[{"vault_id": wiki, "path": SUNK, "changed": mended}]),
              handled(broken, "fixed", notes=[{"vault_id": wiki, "path": SUNK, "changed": mended}, {"vault_id": wiki, "path": SUNK, "changed": "Says why."}]),
              handled(listed, "fixed", notes=[{"vault_id": wiki, "path": INDEX, "changed": "Lists Sunk cost."}]),
              handled(orphan, "review", reason="No obvious home: <b>merge</b> it into Resulting?", notes=[{"vault_id": wiki, "path": SUNK}])]
    assert run.post(f"{API}/lint/{made['id']}", json={"problems": report}).status_code == 200
    put(owner, wiki, RESULTING, CLEAN[RESULTING] + "Your own line.\n", api=UI)
    day = owner.get(CHANGELOG).json()
    [p] = [e for e in day["entries"] if e["kind"] == "lint"]
    last = conn.execute("SELECT commit_sha FROM note_log WHERE run_id = ? AND path = ? ORDER BY id DESC LIMIT 1", (run.run_id, SUNK)).fetchone()[0]
    assert (p["vault_id"], p["job_id"], p["run_id"], p["agent"], p["fixed"], p["skipped"]) == (wiki, made["id"], run.run_id, "curator", 3, 0)
    assert [(n["path"], n["title"], n["type"], n["created"], n["rules"], n["changed"]) for n in p["notes"]] == [
        (SUNK, "Sunk cost", "concept", False, ["shape", "broken_link"], f"{mended} Says why."), (INDEX, "Index", None, False, ["not_in_index"], "Lists Sunk cost.")]
    assert p["notes"][0]["commit"] == last
    [asked] = p["review"]
    assert (asked["path"], asked["title"], asked["rule"], asked["reason"], asked["outcome"], asked["resolved_at"]) == (
        SUNK, "Sunk cost", "orphan", "No obvious home: <b>merge</b> it into Resulting?", "review", None)
    commits = [e for e in day["entries"] if e["kind"] == "commit"]
    assert [(c["run_id"], c["paths"]) for c in commits if c["run_id"] is not None] == [(run.run_id, [BASE])]  # only the note no row names
    assert [(c["provenance"], c["paths"]) for c in commits][0] == ("owner", [RESULTING])
    # One vault in scope shows it; a scope without its vault doesn't.
    assert owner.get(CHANGELOG, params={"vault_id": wiki}).json()["entries"] == day["entries"]
    assert vault_lint.passes(conn, lambda v: None, {}, {wiki + 1}, day["from"], day["to"]) == []
    # Resolved in Needs you, it says what you decided.
    assert owner.post(f"{UI}/ingest/review/{asked['id']}", json={"outcome": "dismissed", "kind": "lint"}).status_code == 200
    [p] = [e for e in owner.get(CHANGELOG).json()["entries"] if e["kind"] == "lint"]
    assert p["review"][0]["outcome"] == "dismissed" and p["review"][0]["resolved_at"]
    # The briefing's count over the same rows: fixed, and waiting for you (none now: dismissed).
    assert vault_lint.linted(conn, day["from"], "2999-01-01T00:00:00.000Z") == {"fixed": 3, "review": 0}


def test_show_older_reaches_a_pass_and_a_hidden_path_is_never_shown(owner, wiki, curator, conn):
    """A pass a month ago is Show older's next day. Git's and Obsidian's folders are hidden from you: a problem there isn't
    shown, nor counted, and a pass of only such is no entry, nor a day Show older lands on (a newer one here)."""
    made = job(owner, wiki, curator)
    with db.write(conn):
        for run_id, path, outcome, at in ((7, SUNK, "skipped", "2026-10-01T09:00:00.000Z"), (7, ".obsidian/Notes.md", "review", "2026-10-01T08:00:00.000Z"),
                                          (8, ".git/Notes.md", "fixed", "2026-10-01T07:00:00.000Z"), (9, ".obsidian/Later.md", "skipped", "2026-10-05T09:00:00.000Z")):
            conn.execute("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, outcome, reason, at) VALUES (?, ?, ?, ?, ?, ?, 'shape', ?, 'Why?', ?)",
                         (made["id"], run_id, curator.id, wiki, path, "0" * 40, outcome, at))
    day = owner.get(CHANGELOG).json()
    assert [e for e in day["entries"] if e["kind"] == "lint"] == [] and day["older"] == "2026-10-01T09:00:00.000Z"
    before = owner.get(CHANGELOG, params={"before": day["older"]}).json()
    assert [(e["run_id"], e["fixed"], e["skipped"], e["notes"], e["review"]) for e in before["entries"] if e["kind"] == "lint"] == [(7, 0, 1, [], [])]
    assert vault_lint.linted(conn, "2026-10-01T00:00:00.000Z", "2026-10-02T00:00:00.000Z") == {"fixed": 1, "review": 1}  # numbers only: in every path
