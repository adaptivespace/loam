"""Agents open issues and add and remove labels through loam's policy (4d, ADR 0063, loam.github_act): a new
issue and every label held unless allowed always for its own kind; an issue sends its title and text only; adding a label asks GitHub
for each first and never lets GitHub make one; names percent-encoded, and the allowlist on the path sent; the isolation
rule, the limits, duplicates, unknown outcomes and the token as for a comment. Against tests/fake_github_api.py, which
makes a label it hasn't got when one is added, as GitHub does: every test ends with nothing made."""

import json
from urllib.parse import quote

import httpx
import pytest

from fake_github_api import OWNER_TOKEN
from test_github_act import FACTS, OUTBOX, error, held_one, logged, poster, reads, reviewer, allowed_always, writes  # noqa: F401  (fixtures)
from test_github_read import AGENTS, API, UI, account, conn, hub  # noqa: F401  (fixtures)
from test_isolation import act, new
from test_mcp import goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from loam import agents, db, github_act
from loam.github_act import Facts, decide
from loam.integrations import github

EMOJI = "🙂" * 50  # 50 characters of 4 bytes: 600 characters percent-encoded, the most a name can be


def issue(agent, repo_id: int, title: str = "The build fails on main", body: str = "Since this morning's change."):
    return agent.post(f"{API}/github/repos/{repo_id}/issues", json={"title": title, "body": body})


def add(agent, repo_id: int, *labels: str, number: int = 7):
    return agent.post(f"{API}/github/repos/{repo_id}/issues/{number}/labels", json={"labels": list(labels)})


def raw(hub) -> list[tuple[str, str]]:
    """Every request to GitHub as sent: its method and path, byte for byte."""
    return [(r.method, r.url.raw_path.decode()) for r in hub.requests]


@pytest.fixture(autouse=True)
def never_made(hub):
    """loam never lets GitHub make a label: whatever a test did, the fake made none."""
    yield
    assert hub.made == []


@pytest.fixture
def direct(owner, account, poster):
    """poster, its comments allowed always on octo-owner/site (a Posts without asking tick, migrated): an issue or a label is
    another kind, held for that."""
    allowed_always(owner, poster, account["site"])
    return poster


def unallowed(words: str, agent: str = "poster", repo: str = "octo-owner/site") -> str:
    return f"{agent} isn't allowed always to {words} on {repo}"


ISSUE, LABEL_ADD, LABEL_REMOVE = "open an issue", "add labels to an issue or a pull request", "remove a label from an issue or a pull request"


# --- the policy: pure, no GitHub ------------------------------------------------------------------------------------------


def test_a_missing_label_is_refused_after_the_isolation_rule_and_before_the_loop_and_every_label_or_issue_holds():
    d = lambda **c: decide(Facts(**{**FACTS.__dict__, **c}))  # noqa: E731
    assert (d(missing=("'wontfix'",)).status, d(missing=("'wontfix'",)).code) == (422, "no_such_label")
    assert d(missing=("'x'",), acting=1, why="all goals").code == "level"  # the level first: its words
    assert d(missing=("'x'",), duplicate=True).code == "no_such_label"
    assert d(missing=("'Bug' (GitHub's is 'bug')",)).reason == (
        "octo-owner/site has no label 'Bug' (GitHub's is 'bug') on GitHub, and loam never makes one: add only labels it has (its Labels page on"
        " GitHub lists them)")
    site = "octo-owner/site"  # an allowance for its kind lets a plain one through; a text holds whatever it says
    assert github_act.held_for({"kind": "label_add", "labels": ["bug"]}, "", site) == []
    assert github_act.held_for({"kind": "label_remove", "labels": ["ok\u200b"]}, "", site) == ["an invisible or direction-changing character: U+200B"]
    assert github_act.held_for({"kind": "issue", "title": "Plain"}, "Plain.", site) == []
    assert github_act.held_for({"kind": "comment"}, "Plain.", site) == []


# --- an issue -----------------------------------------------------------------------------------------------------------


def test_an_issue_is_held_where_comments_are_allowed_always_and_on_post_sends_its_title_and_text_only(owner, account, hub, direct, conn):
    r = issue(direct, account["site"])
    assert r.status_code == 202 and r.json()["reason"] == unallowed(ISSUE), r.text  # comments are allowed always: another kind
    assert writes(hub) == []
    d = held_one(owner)
    assert (d["to"], d["body"], d["github"]) == (["octo-owner/site"], "Since this morning's change.", {
        "kind": "issue", "template": "POST /issues", "words": ISSUE, "repo": "octo-owner/site", "number": None, "title": "The build fails on main",
        "labels": None, "event": None, "commit_id": None, "base": None, "comments": None, "method": None, "path": None, "json": None,
        "content_text": None, "url": "https://github.com/octo-owner/site/issues", "code": None, "covers": None, "allowed_always": False, "may_have_posted": False})
    assert json.loads(conn.execute("SELECT action_json FROM outbox").fetchone()[0]) == {
        "kind": "issue", "number": None, "title": "The build fails on main", "source_id": account["site"], "remote_id": "102"}
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "sent"
    [sent] = writes(hub)
    assert (sent.method, sent.url.raw_path, json.loads(sent.content)) == (
        "POST", b"/repositories/102/issues", {"title": "The build fails on main", "body": "Since this morning's change."})
    approved = logged(conn)[-1]
    assert (approved["action"], approved["kind"], json.loads(approved["recipients_json"])) == ("approved", "POST /issues", ["octo-owner/site"])
    assert approved["result"] == "https://github.com/octo-owner/site/issues/9" and hub.items[(102, 9)]["title"] == "The build fails on main"


def test_an_issues_title_and_text_are_both_checked_for_what_holds(owner, account, poster):
    r = issue(poster, account["site"], "/deploy now", "cc @octo-friend")
    assert r.json()["reason"] == unallowed(ISSUE) + "; a command a bot may act on: /deploy; an @mention: @octo-friend"
    assert "U+202E" in issue(poster, account["site"], "Fix\u202e", "Plain.").json()["reason"]
    assert "longer than 20,000 characters" in issue(poster, account["site"], "t" * 256, "x" * 19_800).json()["reason"]  # together


@pytest.mark.parametrize("body", [{"title": "t" * 257, "body": "x"}, {"title": "", "body": "x"}, {"title": "t", "body": "x" * 65_537},
                                  {"title": "t"}, {"title": "t", "body": "x", "labels": ["bug"]}])  # labels are their own action
def test_an_issue_past_its_limits_or_with_more_is_422_and_asks_github_nothing(account, hub, poster, body):
    asked = len(hub.requests)
    assert poster.post(f"{API}/github/repos/{account['site']}/issues", json=body).status_code == 422 and len(hub.requests) == asked


# --- labels: always held, and never made ---------------------------------------------------------------------------------


def test_every_label_action_is_held_unless_its_own_kind_is_allowed_always_and_asks_for_each_label_first(owner, account, hub, poster, direct, conn):
    asked = len(hub.requests)
    r = add(direct, account["site"], "bug", "docs", "bug")
    assert r.status_code == 202 and r.json()["reason"] == unallowed(LABEL_ADD), r.text  # comments allowed always: not labels
    assert raw(hub)[asked:] == [("GET", "/user"), ("GET", "/repositories/102"), ("GET", "/repositories/102/labels/bug"),
                                ("GET", "/repositories/102/labels/docs")]  # the login, the repository, then each label once
    removed = direct.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/bug")
    assert removed.status_code == 202 and removed.json()["reason"] == unallowed(LABEL_REMOVE)
    assert not any("/labels/" in p for _, p in raw(hub)[asked + 4:])  # removing asks nothing of a label
    adding, removing = owner.get(OUTBOX).json()["drafts"]
    assert (adding["github"]["kind"], adding["github"]["labels"], adding["body"], adding["to"]) == ("label_add", ["bug", "docs"], "", ["octo-owner/site#7"])
    assert (removing["github"]["kind"], removing["github"]["labels"]) == ("label_remove", ["bug"])
    assert writes(hub) == [] and [(e["action"], e["kind"]) for e in logged(conn)] == [
        ("held", "POST /issues/{number}/labels"), ("held", "DELETE /issues/{number}/labels/{name}")]
    held = add(poster, account["site"], "docs", number=8)
    assert held.json()["reason"] == unallowed(LABEL_ADD)
    assert owner.post(f"{OUTBOX}/{adding['id']}/send").json()["status"] == "sent"
    assert owner.post(f"{OUTBOX}/{removing['id']}/send").json()["status"] == "sent"
    assert [(r.method, r.url.raw_path.decode(), r.content) for r in writes(hub)] == [
        ("POST", "/repositories/102/issues/7/labels", b'{"labels": ["bug", "docs"]}'), ("DELETE", "/repositories/102/issues/7/labels/bug", b"")]
    assert [label["name"] for label in hub.items[(102, 7)]["labels"]] == ["docs"]


def test_a_label_github_hasnt_got_is_refused_and_nothing_is_sent_when_asked_or_on_post(owner, account, hub, poster, conn):
    asked = len(hub.requests)
    r = add(poster, account["site"], "bug", "wontfix", "nope", "docs")
    assert error(r) == (422, "no_such_label") and "has no label 'wontfix' on GitHub, and loam never makes one" in r.text
    assert "nope" not in r.text and [p for _, p in raw(hub)[asked:] if "/labels/" in p] == [
        "/repositories/102/labels/bug", "/repositories/102/labels/wontfix"]  # it stops at the first: a refusal costs GitHub no more
    assert error(add(poster, account["site"], "BUG")) == (422, "no_such_label")  # GitHub finds it by another case: its name, not this
    assert "'BUG' (GitHub's is 'bug')" in add(poster, account["site"], "BUG", "docs").text
    assert [(e["action"], e["kind"], e["reason"].split(":")[0]) for e in logged(conn)] == [("refused", "POST /issues/{number}/labels", "no_such_label")] * 3
    assert add(poster, account["site"], "docs").status_code == 202
    hub.labels[102].remove("docs")  # deleted on GitHub while it waits: Post would make it again
    d = held_one(owner)
    refused = owner.post(f"{OUTBOX}/{d['id']}/send")
    assert error(refused) == (409, "no_such_label") and held_one(owner)["status"] == "held"
    hub.labels[102].append("docs")
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "sent"
    assert [json.loads(w.content) for w in writes(hub)] == [{"labels": ["docs"]}]


def test_removing_a_label_the_issue_hasnt_got_fails_on_post_and_stays_held(owner, account, hub, poster):
    assert poster.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/docs").status_code == 202
    failed = owner.post(f"{OUTBOX}/{held_one(owner)['id']}/send")
    assert error(failed) == (404, "not_found") and "or no label 'docs' on it" in failed.text
    assert held_one(owner)["error"].startswith("GitHub has no issue or pull request #7 in octo-owner/site, or no label 'docs'")


# --- names: dots, encoding, the allowlist ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".", "..", "...", "../labels", "a/../b", "../../3/labels/x", "bug/", "a//b", "/bug"])
def test_a_name_of_only_dots_is_422_before_anything_else(account, hub, poster, name):
    """A part between `/` that's empty or only dots, as MCP refuses it: `..%2Flabels` is `…/labels` (every label) to a
    server that decodes before it normalizes (the review)."""
    asked = len(hub.requests)
    assert add(poster, account["site"], "bug", name).status_code == 422
    encoded = quote(name, safe="").replace(".", "%2E")  # as a client sends it, so its library doesn't take the dots for a path's
    assert poster.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/{encoded}").status_code == 422
    failed, said = poster.tool("remove_github_label", repo_id=account["site"], number=7, name=name)
    assert failed and said["error"]["code"] == "invalid"
    failed, said = poster.tool("add_github_labels", repo_id=account["site"], number=7, labels=[name])
    assert failed and "only dots" in json.dumps(said)
    assert len(hub.requests) == asked


@pytest.mark.parametrize("name, encoded", [("%2E%2E", "%252E%252E"), ("a/b", "a%2Fb"), ("é b/c", "%C3%A9%20b%2Fc"), ("~v1.2_x-y", "~v1.2_x-y"),
                                           (EMOJI, "%F0%9F%99%82" * 50)])
def test_a_name_is_sent_percent_encoded_and_the_allowlist_passes_it_only_as_sent(owner, account, hub, poster, name, encoded):
    hub.labels[102].append(name)
    hub.items[(102, 7)]["labels"].append({"name": name})
    failed, said = poster.tool("add_github_labels", repo_id=account["site"], number=8, labels=[name])
    assert not failed and said["status"] == "held", said
    assert ("GET", f"/repositories/102/labels/{encoded}") in raw(hub)
    failed, said = poster.tool("remove_github_label", repo_id=account["site"], number=7, name=name)
    assert not failed and said["status"] == "held", said
    adding, removing = owner.get(OUTBOX).json()["drafts"]
    assert adding["github"]["labels"] == removing["github"]["labels"] == [name]  # raw, as the agent named it
    assert owner.post(f"{OUTBOX}/{adding['id']}/send").json()["status"] == "sent"
    assert owner.post(f"{OUTBOX}/{removing['id']}/send").json()["status"] == "sent"
    assert [(r.method, r.url.raw_path.decode()) for r in writes(hub)] == [
        ("POST", "/repositories/102/issues/8/labels"), ("DELETE", f"/repositories/102/issues/7/labels/{encoded}")]
    assert json.loads(writes(hub)[0].content) == {"labels": [name]}
    assert hub.items[(102, 8)]["labels"][-1] == {"name": name} and {"name": name} not in hub.items[(102, 7)]["labels"]


def test_a_name_over_50_characters_or_more_than_20_labels_is_422(account, hub, poster):
    asked = len(hub.requests)
    assert add(poster, account["site"], EMOJI + "🙂").status_code == 422
    assert add(poster, account["site"], *[f"l{i}" for i in range(21)]).status_code == 422
    assert add(poster, account["site"]).status_code == 422
    assert poster.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/{'x' * 51}").status_code == 422
    lone = poster.post(f"{API}/github/repos/{account['site']}/issues/7/labels", content='{"labels": ["a\\ud800"]}',  # JSON's escape of one
                       headers={"Content-Type": "application/json"})
    assert lone.status_code == 422 and "valid string" in lone.text, lone.text  # pydantic's: no percent-encoding has one
    assert len(hub.requests) == asked


@pytest.mark.parametrize("path, ok", [
    ("/repositories/1/issues/2/labels/a%2Fb", True), ("/repositories/1/issues/2/labels/%252E%252E", True),
    ("/repositories/1/issues/2/labels/" + "%F0%9F%99%82" * 50, True),
    # any write under the repository is the token's to allow, on the reads' guard: these are other writes now
    ("/repositories/1/issues/2/labels/" + "%F0%9F%99%82" * 50 + "a", True), ("/repositories/1/issues/2/labels/a/b", True),
    ("/repositories/1/issues/2/labels", True), ("/repositories/1/labels/bug", True),
    ("/repositories/1/issues/2/labels/..", False), ("/repositories/1/issues/2/labels/.", False),
    ("/repositories/1/issues/2/labels/%2E%2E", False),  # an escaped dot: `..` to a server that decodes first
    ("/repositories/1/issues/2/labels/%2e", False), ("/repositories/1/issues/2/labels/%", False), ("/repositories/1/issues/2/labels/a b", False),
    ("/repositories/1/issues/2/labels/", False),
])
def test_a_label_removal_is_allowed_only_as_quote_sends_it(path, ok):
    if ok:
        github.allowed("DELETE", path)
    else:
        with pytest.raises(github.Unlisted):
            github.allowed("DELETE", path)


# --- the isolation rule, the limits, duplicates, unknown outcomes, the token ---------------------------------------------


def test_a_restricted_run_labels_restricted_repositories_until_it_reads_something_private_and_a_refusal_sends_github_no_name(
        app, owner, account, hub, reviewer, orchestrator, conn):
    hub.labels[104].append("needs-review")
    asked = len(hub.requests)
    assert error(add(reviewer, account["site"], "bug")) == (403, "level")  # outside a run too, at its own level: restricted
    run = run_as(app, owner, orchestrator, reviewer)
    reads(run, account["infra"], 5, "pulls")  # restricted
    assert error(add(run, account["site"], "bug")) == (403, "level")  # its content would go public
    assert not any("labels" in p for _, p in raw(hub)[asked:])  # a refused name reaches no GitHub address
    assert add(run, account["infra"], "needs-review", number=5).status_code == 202
    assert issue(run, account["infra"]).status_code == 202
    persona = new(app, owner, "persona", ["read", "write"])
    g = goal(owner, title="Review the platform change", assignee_id=reviewer.id)
    assert persona.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "The Acme merger closes on Friday"}).status_code == 201
    assert run.get(f"{API}/goals/{g['id']}/comments").status_code == 200  # handed over: restricted, as the run is
    assert run.delete(f"{API}/github/repos/{account['infra']}/issues/5/labels/needs-review").status_code == 202
    labelled, opened, removed = owner.get(OUTBOX).json()["drafts"]
    assert [r[0] for r in conn.execute("SELECT level FROM outbox")] == [1] * 3  # the run's, as it wrote them
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}).status_code == 200
    agents.taint(conn, run.run_id, 2, "Notes, a private vault")  # it reads the vault (loam.notes.access raises the run there)
    asked = len(hub.requests)
    assert error(add(run, account["infra"], "needs-review", number=6)) == (403, "level")  # private now: above infra
    assert len(hub.requests) == asked
    assert error(owner.post(f"{OUTBOX}/{labelled['id']}/send")) == (409, "level")  # not on Post either
    assert error(owner.post(f"{OUTBOX}/{opened['id']}/send")) == (409, "level")
    assert writes(hub) == []


def test_a_restricted_run_labels_no_public_repository(app, owner, account, hub, orchestrator):
    keeper = new(app, owner, "keeper", ["read", "write"], act(account, "notes", "site"))  # restricted: all goals, notes
    run = run_as(app, owner, orchestrator, keeper)
    reads(run, account["notes"], 3)  # restricted
    asked = len(hub.requests)
    assert error(add(run, account["site"], "bug")) == (403, "level")
    assert len(hub.requests) == asked
    assert issue(run, account["notes"]).status_code == 202  # restricted, at its level


def test_the_same_labels_twice_are_a_duplicate_and_labels_count_toward_the_limits(owner, account, hub, poster):
    assert add(poster, account["site"], "bug").status_code == 202
    assert error(add(poster, account["site"], "bug")) == (409, "duplicate")
    assert error(add(poster, account["site"], "bug", "bug")) == (409, "duplicate")  # each name once: the same action
    assert add(poster, account["site"], "docs", "bug").status_code == 202  # another order is another action
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"max_sends_per_hour": 3}).status_code == 200
    assert issue(poster, account["site"]).status_code == 202
    assert error(issue(poster, account["site"])) == (409, "duplicate")
    assert error(poster.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/bug")) == (429, "rate_limited")
    assert writes(hub) == []


@pytest.mark.parametrize("fails", ["timeout", 502])
def test_an_unknown_outcome_on_post_stays_held_and_says_look_first(owner, account, hub, poster, fails):
    assert issue(poster, account["site"]).status_code == 202
    assert poster.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/bug").status_code == 202
    hub.write_fails = fails
    for d in owner.get(OUTBOX).json()["drafts"]:
        unknown = owner.post(f"{OUTBOX}/{d['id']}/send")
        assert error(unknown) == (503, "github_unavailable") and "look on GitHub before you allow it again" in unknown.text
    assert [(d["status"], d["github"]["may_have_posted"]) for d in owner.get(OUTBOX).json()["drafts"]] == [("held", True)] * 2
    assert len(writes(hub)) == 2  # each sent once, never again by loam
    assert error(issue(poster, account["site"])) == (409, "duplicate")  # still waiting: its retry is a duplicate


def test_a_label_github_answers_elsewhere_is_one_it_hasnt_got_when_asked_and_on_post(owner, account, hub, poster, monkeypatch):
    assert add(poster, account["site"], "docs").status_code == 202
    real = hub._read
    moved = httpx.Response(301, json={"message": "Moved Permanently"}, headers={"Location": "https://api.github.com/repositories/102/labels/doc"})
    monkeypatch.setattr(hub, "_read", lambda request, rid, rest: moved if "/labels/" in rest else real(request, rid, rest))  # renamed since
    r = add(poster, account["site"], "bug")
    assert error(r) == (422, "no_such_label") and "'bug'" in r.text
    assert error(owner.post(f"{OUTBOX}/{held_one(owner)['id']}/send")) == (409, "no_such_label") and held_one(owner)["status"] == "held"
    assert writes(hub) == [] and all(r.url.host == "api.github.com" and not r.url.path.endswith("/doc") for r in hub.requests)  # never followed


def test_a_label_check_github_cant_answer_is_a_failure_and_nothing_is_held(owner, account, hub, poster, conn, monkeypatch):
    real = hub._read
    monkeypatch.setattr(hub, "_read", lambda request, rid, rest: httpx.Response(502, json={}) if "/labels/" in rest else real(request, rid, rest))
    assert error(add(poster, account["site"], "bug")) == (503, "github_unavailable")
    assert logged(conn)[-1]["action"] == "failed" and owner.get(OUTBOX).json()["drafts"] == [] and writes(hub) == []


def test_the_token_is_in_no_answer_no_log_and_no_held_row(owner, account, hub, direct, conn):
    answers = [issue(direct, account["site"]).text, add(direct, account["site"], "bug").text, add(direct, account["site"], "nope").text,
               direct.delete(f"{API}/github/repos/{account['site']}/issues/7/labels/bug").text]
    hub.permissions = "issues=write"
    answers += [owner.post(f"{OUTBOX}/{d['id']}/send").text for d in owner.get(OUTBOX).json()["drafts"]]  # refused by GitHub
    hub.permissions, hub.write_fails = None, "timeout"
    answers += [owner.post(f"{OUTBOX}/{d['id']}/send").text for d in owner.get(OUTBOX).json()["drafts"]]  # unknown
    hub.write_fails = None
    answers += [owner.post(f"{OUTBOX}/{d['id']}/send").text for d in owner.get(OUTBOX).json()["drafts"]]  # posted
    answers += [owner.get(OUTBOX).text, owner.get(f"{UI}/gateway/log").text]
    dumped = json.dumps([dict(r) for t in ("outbox", "gateway_log") for r in conn.execute(f"SELECT * FROM {t}")])
    assert all(OWNER_TOKEN not in a for a in answers) and OWNER_TOKEN not in dumped
    assert {e["kind"] for e in logged(conn)} == {"POST /issues", "POST /issues/{number}/labels", "DELETE /issues/{number}/labels/{name}"}
