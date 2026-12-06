"""Agents act on GitHub through loam's policy (4c, ADR 0063, loam.github_act): Allow always, the
policy in its order (pure, then against tests/fake_github_api.py, never the real GitHub), each hold's words, the level
rule's refusals (ADR 0066), the loop's limits, held actions in Approvals with Post's checks again and Discard, the audit, the one
write (exactly one request, by repository id, on the allowlist as sent) and its failures, and the check by hand
(`loam github act-check`) against a fake of its one repository."""

import itertools
import json
import re
from contextlib import closing
from datetime import timedelta

import httpx
import pytest

from fake_github_api import OWNER_TOKEN
from test_github_read import AGENTS, API, INT, UI, account, conn, hub, read  # noqa: F401  (fixtures)
from test_isolation import act, ended, new as made
from test_mcp import goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from test_integrations import sync
from loam import agents, cli, db, gateway, github_act
from loam.integrations import github
from loam.github_act import ACCOUNT_PER_HOUR, Facts, decide, holds

OUTBOX = f"{UI}/outbox"


def comment(agent, repo_id: int, body: str = "Looks right to me.", number: int = 7):
    return agent.post(f"{API}/github/repos/{repo_id}/issues/{number}/comments", json={"body": body})


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def writes(hub) -> list:
    return [r for r in hub.requests if r.method != "GET"]



def new(app, owner, name: str, scopes: list[str], github: list[dict] | None = None, clearance: str = "private"):
    """test_isolation.new, at `private` clearance (ADR 0066): these agents act on octo-owner/notes once it's made private
    (`tick_only_me`), and a grant on a repository above an agent's clearance reads, and so acts on, nothing."""
    return made(app, owner, name, scopes, github, clearance)

def reads(run, repo_id: int, number: int, kind: str = "issues") -> None:
    """The run reads the repository first (an issue or a pull request): what puts it at the repository's level (ADR
    0066: a run starts at what its bundle hands it, not at its agent's reach)."""
    assert run.get(f"{API}/github/repos/{repo_id}/{kind}/{number}").status_code == 200


def logged(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM gateway_log WHERE channel = 'github' ORDER BY id")]


def tick_only_me(owner, account: dict) -> None:
    """The repository made private: what Only me was (ADR 0066)."""
    r = owner.patch(f"{INT}/{account['id']}/sources/{account['notes']}", json={"level": "private", "code": owner.code()})
    assert r.status_code == 200, r.text


COMMENT = "POST /issues/{number}/comments"  # the kind a comment is (github_act.kind)


def allowed_always(owner, agent, source_id: int, kind: str = COMMENT) -> None:
    """An Allow always as the migration of a Posts without asking tick makes it: no code."""
    with closing(db.connect(owner.app.state.settings.db_path)) as c, c:
        c.execute("INSERT INTO github_allowance (agent_id, source_id, kind, created_at) VALUES (?, ?, ?, 'x')", (agent.id, source_id, kind))


@pytest.fixture
def reviewer(app, owner, account):
    """Acts on example-org/infra (shared) and octo-owner/site (public): at `restricted`, infra's level."""
    return new(app, owner, "reviewer", ["assigned", "write"], act(account, "infra", "site"))


@pytest.fixture
def poster(app, owner, account):
    """Acts on octo-owner/site (public) only, reads nothing private: unrestricted."""
    return new(app, owner, "poster", ["write"], act(account, "site"))


# --- the policy: pure, no GitHub --------------------------------------------------------------------------------------

FACTS = Facts(agent="poster", stopped=False, paused=False, level="act", enabled=True, account="Personal on GitHub", repo="octo-owner/site",
              repo_level="standard", allowed=True, words="comment on an issue or a pull request")


@pytest.mark.parametrize("changes, expected", [
    ({}, ("send", None)),
    ({"stopped": True, "paused": True, "level": None}, ("refuse", "gateway_stopped")),  # in this order
    ({"paused": True, "level": None}, ("refuse", "agent_paused")),
    ({"level": None, "enabled": False}, ("refuse", "not_found")),  # an agent can't learn a repository exists
    ({"enabled": False, "level": "read"}, ("refuse", "channel_disabled")),
    ({"level": "read", "gone": True}, ("refuse", "no_grant")),
    ({"gone": True, "archived": True}, ("refuse", "gone")),
    ({"archived": True, "acting": 1, "why": "all goals"}, ("refuse", "archived")),
    ({"acting": 1, "why": "all goals"}, ("refuse", "level")),  # above a public one
    ({"acting": 1, "why": "all goals", "repo_level": "restricted"}, ("send", None)),  # at its level: what isolation was for, and more
    ({"acting": 1, "why": "all goals", "repo_level": "private"}, ("send", None)),
    ({"acting": 2, "why": "contacts", "repo_level": "restricted"}, ("refuse", "level")),  # anything private stops it
    ({"acting": 2, "why": "contacts", "repo_level": "private"}, ("send", None)),
    ({"repo_level": "restricted"}, ("send", None)),  # writing up: GitHub says it isn't public now, and the run read nothing
    ({"acting": 1, "why": "all goals", "duplicate": True}, ("refuse", "level")),  # the level before the loop
    ({"duplicate": True, "sent": 10}, ("refuse", "duplicate")),
    ({"sent": 10, "account_sent": 30}, ("refuse", "rate_limited")),
    ({"sent": 9, "account_sent": 30}, ("refuse", "rate_limited")),
    ({"sent": 9, "account_sent": 29, "allowed": False}, ("hold", None)),
    ({"holds": ("an @mention: @octo-friend",)}, ("hold", None)),  # an allowance lifts only "not allowed always"
])
def test_the_policy_decides_in_order(changes, expected):
    d = decide(Facts(**{**FACTS.__dict__, **changes}))
    assert (d.action, d.code) == expected, d


def test_each_step_says_why_in_its_own_words():
    d = lambda **c: decide(Facts(**{**FACTS.__dict__, **c}))  # noqa: E731
    assert (d(stopped=True).status, d(stopped=True).reason) == (403, "All outgoing agent messages and GitHub actions are stopped (Settings → Approval rules)")
    assert (d(level=None).status, d(gone=True).status, d(archived=True).status) == (404, 404, 409)
    assert d(level="read").reason == "poster may only read octo-owner/site: acting there needs read and act (its owner's to give)"
    assert d(acting=1, why="all goals").reason == (
        "poster read all goals, so it writes only to restricted repositories or above, and octo-owner/site is standard (as of loam's last"
        " sync). Nothing was written")
    assert d(sent=10, sent_frees=12).status == 429 and d(sent=10, sent_frees=12).reason == (
        "poster acted on GitHub 10 times in the last hour, its limit; the next one frees up in 12 min")
    assert d(account_sent=30, account_frees=3).reason == (
        "Agents' GitHub actions on Personal on GitHub reached 30 in the last hour (sent, held, failed, or refused after loam asked GitHub), its"
        " limit; the next one frees up in 3 min")
    assert d(acting=2, why="Notes, a private vault", repo_level="restricted", fresh=True).reason == (
        "poster read Notes, a private vault, so it writes only to private repositories, and octo-owner/site is restricted (GitHub says it is"
        " now). Nothing was written")
    assert d(allowed=False, holds=("an @mention: @a",)).reason == (
        "poster isn't allowed always to comment on an issue or a pull request on octo-owner/site; an @mention: @a")
    assert d(acting=1, why="all goals", repo_level="restricted").reason == "" and d().reason == ""


@pytest.mark.parametrize("text, reason", [
    ("/lgtm", "a command a bot may act on: /lgtm"),
    ("Thanks!\n  > /approve now", "a command a bot may act on: /approve"),
    ("bors r+", "a command a bot may act on: bors"),
    ("Thanks!\u00a0/lgtm", "a command a bot may act on: /lgtm"),  # after a no-break space
    ("\u3000/lgtm", "a command a bot may act on: /lgtm"),  # an ideographic space
    ("\u00a0bors r+", "a command a bot may act on: bors"),
    ("ok\r/lgtm", "a command a bot may act on: /lgtm"),
    ("ok\u2028/lgtm", "a command a bot may act on: /lgtm"),
    ("ok\u2029/lgtm", "a command a bot may act on: /lgtm"),
    ("Ship it, then /deploy please", "a command a bot may act on: /deploy"),  # mid-line: a workflow's contains() fires
    ("- /hold", "a command a bot may act on: /hold"),
    ("_@alice_", "an @mention: @alice"),
    ("__@alice__", "an @mention: @alice"),
    ("&#64;alice", "an @mention: @alice"),
    ("&commat;alice", "an @mention: @alice"),
    ("_example-org/infra#12_", "a reference to another repository: example-org/infra#12"),
    ("example-org&#47;infra#12", "a reference to another repository: example-org/infra#12"),
    ("mail ana@example.org", "an email address, which GitHub links: ana@example.org"),
    ("<ana@example.org>", "an email address, which GitHub links: ana@example.org"),
    ("javascript://github.com/octo-owner/site/%0aalert", "a link loam can't place: javascript://github.com/octo-owner/site/%0aalert"),
    ("> [x]: /example-org/infra\n\n[see][x]", "a link loam can't place: /example-org/infra"),  # a definition in a quote
    ("- [x]: ../../evil", "a link loam can't place: ../../evil"),  # in a list item
    ("https://github.com/octo-owner/site/releases/latest/download/x.sh",
     "a download from github.com: https://github.com/octo-owner/site/releases/latest/download/x.sh"),
    ("https://github.com/octo-owner/site/zipball/main", "a download from github.com: https://github.com/octo-owner/site/zipball/main"),
    ("https://github.com/octo-owner/site/tarball/main", "a download from github.com: https://github.com/octo-owner/site/tarball/main"),
    ("https://github.com/octo-owner/site/blob/main/x.sh?raw=true", "a download from github.com: https://github.com/octo-owner/site/blob/main/x.sh?raw=true"),
    ("```suggestion\nnew line\n```", "a suggestion block: one click on GitHub commits it"),
    ("See example-org/infra#3", "a reference to another repository: example-org/infra#3"),
    ("Fixed in example-org/infra@abc1234", "a reference to another repository: example-org/infra@abc1234"),
    ("Fixed in octo-friend@abc1234def", "a commit of another repository: octo-friend@abc1234def"),
    ("![x](https://evil.example/p.png?d=secret)", "a link or an image to another host: evil.example"),
    ("<img src='//evil.example/p.png'>", "a link or an image to another host: evil.example"),
    ("see www.evil.example/x", "a link or an image to another host: www.evil.example"),
    ("https://gist.github.com/octo-friend/1", "a link or an image to another host: gist.github.com"),
    ("https://raw.githubusercontent.com/octo-owner/site/main/x", "a link or an image to another host: raw.githubusercontent.com"),
    ("https://octo-friend.github.io/page", "a link or an image to another host: octo-friend.github.io"),
    ("https://github.com@evil.example/octo-owner/site", "a link or an image to another host: evil.example"),
    ("https://evil.example\\@github.com/octo-owner/site", "a link or an image to another host: evil.example"),  # a browser's \ is a /
    ("https://github.com:8443/octo-owner/site", "a link or an image to another host: github.com"),
    ("https://github.com/example-org/infra/pull/5", "a github.com link outside octo-owner/site: https://github.com/example-org/infra/pull/5"),
    ("https://github.com/octo-friend", "a github.com link outside octo-owner/site: https://github.com/octo-friend"),
    ("https://github.com/octo-owner/site/../../evil/x", "a github.com link loam can't place: https://github.com/octo-owner/site/../../evil/x"),
    ("https://github.com/octo-owner/site/releases/download/v1/x.sh", "a download from github.com: https://github.com/octo-owner/site/releases/download/v1/x.sh"),
    ("[the plan](/example-org/infra/issues/1)", "a link loam can't place: /example-org/infra/issues/1"),
    ("<a href=\"&#47;&#47;evil.example\">x</a>", "a link loam can't place: &#47;&#47;evil.example"),
    ("cc @octo-friend", "an @mention: @octo-friend"),
    ("ping @example-org/reviewers", "an @mention: @example-org/reviewers"),
    ("ok\u200b", "an invisible or direction-changing character: U+200B"),
    ("abc\u202edcba", "an invisible or direction-changing character: U+202E"),
    ("abc&#x202E;def", "an invisible or direction-changing character: U+202E"),  # as entities GitHub renders
    ("a&#8203;b", "an invisible or direction-changing character: U+200B"),
    ("a&zwj;b", "an invisible or direction-changing character: U+200D"),
    ("a\u034fb", "an invisible or direction-changing character: U+034F"),  # default-ignorable, not a format character
    ("a\u17b4b", "an invisible or direction-changing character: U+17B4"),
    ("a\u180bb", "an invisible or direction-changing character: U+180B"),
    ("a\u2800b", "an invisible or direction-changing character: U+2800"),  # the blank braille pattern
    ("a\U000e0100b", "an invisible or direction-changing character: U+E0100"),
    ("x" * 20_001, "longer than 20,000 characters"),
])
def test_each_hold_on_a_text_says_what_it_found(text, reason):
    assert reason in holds(text, "octo-owner/site"), holds(text, "octo-owner/site")


@pytest.mark.parametrize("text", [
    "Looks right to me. The test covers #7 and GH-7, and octo-owner/site#3.",
    "See https://github.com/octo-owner/site/pull/7/files#diff-1 and [the issue](https://github.com/OCTO-OWNER/site/issues/3).",
    "[above](#discussion_r1). A path mid-line: src/lib/x.ts, and/or a ratio 3/4.",
    "http://github.com/octo-owner/site/issues/3 and https://github.com/octo-owner/site/blob/main/README.md",
    "Tabs\tand\r\nline ends are fine; so are é, ✓ and 🙂.",
])
def test_a_plain_comment_holds_for_nothing(text):
    assert holds(text, "octo-owner/site") == []


def test_the_content_hash_is_the_canonical_action_its_text_included():
    one = github_act.content_hash({"kind": "comment", "number": 7, "source_id": 3, "remote_id": "102"}, "Hi")
    assert one == github_act.content_hash({"remote_id": "102", "source_id": 3, "number": 7, "kind": "comment"}, "Hi")  # keys sorted
    assert one != github_act.content_hash({"kind": "comment", "number": 7, "source_id": 3, "remote_id": "102"}, "Hi!")
    assert one != github_act.content_hash({"kind": "comment", "number": 8, "source_id": 3, "remote_id": "102"}, "Hi")


# --- grants: no `direct` any more ----------------------------------------------------------------------------------


def test_a_grant_has_no_direct_and_an_old_version_with_one_restores_without_it(owner, account, poster, conn):
    r = owner.get(f"{AGENTS}/{poster.id}").json()
    assert r["github_grants"] == [{"account_id": account["id"], "level": "act", "repos": [account["site"]]}]
    refused = owner.patch(f"{AGENTS}/{poster.id}", json={"github_grants": [act(account, "site")[0] | {"direct": [account["site"]]}]})
    assert refused.status_code == 422  # Posts without asking is gone: an Allow always in Approvals instead
    with conn:  # a version saved earlier, with a tick
        conn.execute("UPDATE agent_version SET snapshot_json = json_set(snapshot_json, '$.github_grants_json', ?) WHERE agent_id = ? AND version = 1",
                     (json.dumps([act(account, "site")[0] | {"direct": [account["site"]]}]), poster.id))
    restored = owner.post(f"{AGENTS}/{poster.id}/versions/1/restore")
    assert restored.status_code == 200 and restored.json()["github_grants"] == [{"account_id": account["id"], "level": "act", "repos": [account["site"]]}]
    assert conn.execute("SELECT count(*) FROM github_allowance").fetchone()[0] == 0  # restoring widens nothing


# --- refused before GitHub is asked -----------------------------------------------------------------------------------


def test_a_refusal_on_what_loam_knows_asks_github_nothing_and_is_logged(app, owner, account, hub, poster, reviewer, conn, orchestrator):
    keeper = new(app, owner, "keeper", ["read", "write"], act(account, "site"))  # restricted: it reads all goals
    reader = new(app, owner, "reader", ["write"], read(account, "site"))
    asked = len(hub.requests)
    assert error(comment(reader, account["site"])) == (403, "no_grant")
    assert error(comment(poster, account["infra"])) == (404, "not_found")  # no grant reaches it
    assert error(comment(poster, 10_000)) == (404, "not_found")  # no such repository at all
    keeping = run_as(app, owner, orchestrator, keeper)
    assert keeping.get(f"{API}/tags").status_code == 200  # all goals: restricted
    assert error(comment(keeping, account["site"])) == (403, "level")
    assert error(comment(reviewer, account["site"])) == (403, "level")  # outside a run, at its own level: infra's
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"state": "paused"}).status_code == 200
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"state": "enabled"}).status_code == 200
    assert owner.patch(f"{UI}/gateway/stop", json={"stopped": True}).status_code == 200
    assert error(comment(poster, account["site"])) == (403, "gateway_stopped")
    assert owner.patch(f"{UI}/gateway/stop", json={"stopped": False}).status_code == 200
    assert owner.patch(f"{INT}/{account['id']}", json={"enabled": False}).status_code == 200
    assert error(comment(poster, account["site"])) == (403, "channel_disabled")
    assert len(hub.requests) == asked  # not one request: a refusal costs GitHub nothing
    assert [(e["action"], e["reason"].split(":")[0], e["kind"]) for e in logged(conn)] == [
        ("refused", "no_grant", COMMENT), ("refused", "not_found", COMMENT), ("refused", "level", COMMENT),
        ("refused", "level", COMMENT), ("refused", "gateway_stopped", COMMENT), ("refused", "channel_disabled", COMMENT)]
    assert {e["repo_id"] for e in logged(conn)} == {"102", "104"}  # GitHub's repository id


# --- held: what Approvals shows ---------------------------------------------------------------------------------------


def test_a_comment_not_allowed_always_is_held_whole_and_shown_raw_and_nothing_is_written(owner, account, hub, poster, conn):
    text = "Looks right.\u200b See https://evil.example/x"
    r = comment(poster, account["site"], text)
    assert r.status_code == 202 and r.json()["status"] == "held", r.text
    assert r.json()["reason"] == ("poster isn't allowed always to comment on an issue or a pull request on octo-owner/site; a link or an image"
                                  " to another host: evil.example; an invisible or direction-changing character: U+200B")
    assert writes(hub) == [] and {r.url.path for r in hub.requests[-2:]} == {"/user", "/repositories/102"}  # the login, then the repository
    asked = len(hub.requests)
    queue = owner.get(OUTBOX).json()
    assert len(hub.requests) == asked  # Approvals asks GitHub nothing
    [d] = queue["drafts"]
    assert queue["held"] == 1
    assert {k: d[k] for k in ("agent", "account", "channel", "to", "body", "subject", "status", "github")} == {
        "agent": "poster", "account": "Personal on GitHub", "channel": "github", "to": ["octo-owner/site#7"], "body": text, "subject": None, "status": "held",
        "github": {"kind": "comment", "template": COMMENT, "words": "comment on an issue or a pull request", "repo": "octo-owner/site", "number": 7,
                   "title": None, "labels": None, "event": None, "commit_id": None, "base": None, "comments": None, "method": None, "path": None,
                   "json": None, "content_text": None, "url": "https://github.com/octo-owner/site/issues/7", "code": None, "covers": None, "allowed_always": False, "may_have_posted": False}}
    row = dict(conn.execute("SELECT * FROM outbox WHERE id = ?", (d["id"],)).fetchone())
    assert json.loads(row["action_json"]) == {"kind": "comment", "source_id": account["site"], "remote_id": "102", "number": 7}
    assert row["level"] == 0
    assert row["content_hash"] == github_act.content_hash(json.loads(row["action_json"]), text)
    [entry] = owner.get(f"{UI}/gateway/log").json()["log"]
    assert {k: entry[k] for k in ("action", "channel", "to", "content_hash", "repo_id", "kind", "result", "outbox_id", "run_id")} == {
        "action": "held", "channel": "github", "to": ["octo-owner/site#7"], "content_hash": row["content_hash"], "repo_id": "102", "kind": COMMENT,
        "result": None, "outbox_id": d["id"], "run_id": None}


def test_an_allowance_lifts_only_not_allowed_always(owner, account, hub, poster):
    allowed_always(owner, poster, account["site"])
    for text, why in (("cc @octo-friend", "an @mention: @octo-friend"), ("/lgtm", "a command a bot may act on: /lgtm"),
                      ("See example-org/infra#3", "a reference to another repository: example-org/infra#3"),
                      ("![x](https://evil.example/p.png)", "a link or an image to another host: evil.example"),
                      ("ok\u200b", "an invisible or direction-changing character: U+200B")):
        held = comment(poster, account["site"], text)
        assert held.status_code == 202 and held.json()["reason"] == "poster is allowed always to comment on an issue or a pull request on octo-owner/site, but this one is held because its text holds " + why, text
    assert writes(hub) == []
    assert {d["github"]["allowed_always"] for d in owner.get(OUTBOX).json()["drafts"]} == {True}  # Approvals says why it waits


def test_the_same_comment_twice_in_an_hour_is_refused_and_so_is_past_the_agents_limit_or_the_accounts(app, owner, account, hub, poster, conn):
    assert comment(poster, account["site"]).status_code == 202
    assert error(comment(poster, account["site"])) == (409, "duplicate")
    assert comment(poster, account["site"], number=8).status_code == 202  # another issue is another action
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"max_sends_per_hour": 3}).status_code == 200
    assert comment(poster, account["site"], "Third.").status_code == 202
    limited = comment(poster, account["site"], "Fourth.")
    assert error(limited) == (429, "rate_limited") and "frees up in 60 min" in limited.text
    other = new(app, owner, "other", ["write"], act(account, "site"))
    with conn:  # 27 more of the account's in the last hour, by agents that came and went: 30 with poster's 3
        conn.executemany("INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, by_id, kind)"
                         " VALUES (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), 999, ?, 'github', ?, '[]', ?, 999, 'comment')",
                         [(account["id"], "sent" if i % 2 else "held", f"h{i}") for i in range(27)])
        conn.execute("INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, by_id, kind)"
                     " VALUES (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), 999, ?, 'github', 'refused', '[]', 'r', 999, 'comment')", (account["id"],))
    capped = comment(other, account["site"])
    assert error(capped) == (429, "rate_limited") and "on Personal on GitHub reached 30 in the last hour" in capped.text  # refused ones don't count
    assert writes(hub) == []


# --- the level rule (ADR 0066) -----------------------------------------------------------------------------------------


def test_a_restricted_run_writes_to_a_restricted_repository_not_a_public_one_and_its_hold_records_its_level(app, owner, account, hub, reviewer,
                                                                                                         orchestrator, conn):
    run = run_as(app, owner, orchestrator, reviewer)
    reads(run, account["infra"], 5, "pulls")
    r = comment(run, account["infra"], number=5)
    assert r.status_code == 202 and r.json()["reason"] == "reviewer isn't allowed always to comment on an issue or a pull request on example-org/infra"
    assert conn.execute("SELECT level FROM outbox").fetchone()[0] == 1  # the run's, as it wrote it
    refused = comment(run, account["site"])
    assert error(refused) == (403, "level")  # its content would go public
    assert refused.json()["error"]["message"] == (
        "reviewer read example-org/infra, a restricted repository, so it writes only to restricted repositories or above, and"
        " octo-owner/site is standard (as of loam's last sync). Nothing was written")
    assert writes(hub) == []


def test_another_agents_restricted_comment_no_longer_stops_it_but_a_private_vault_does(app, owner, account, reviewer, orchestrator, conn):
    """ADR 0066's behaviour change: reading other restricted material (another agent's comment) leaves a run on a restricted
    repository at `restricted`, so it still writes there; reading anything private stops it."""
    persona = new(app, owner, "persona", ["read", "write"])
    run = run_as(app, owner, orchestrator, reviewer)
    reads(run, account["infra"], 5, "pulls")
    g = goal(owner, title="Review the platform change", assignee_id=reviewer.id)
    assert persona.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "The Acme merger closes on Friday"}).status_code == 201
    assert comment(run, account["infra"], "First.", number=5).status_code == 202
    assert run.get(f"{API}/goals/{g['id']}/comments").status_code == 200  # handed over: the run stays at restricted
    assert conn.execute("SELECT level FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] == 1
    assert comment(run, account["infra"], "Second.", number=5).status_code == 202
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}).status_code == 200  # private
    agents.taint(conn, run.run_id, 2, "Notes, a private vault")  # it reads the vault (loam.notes.access raises the run there)
    assert error(comment(run, account["infra"], "Third.", number=5)) == (403, "level")


def test_a_repository_made_public_is_standard_and_a_restricted_run_is_refused_there_on_githubs_answer(app, owner, account, hub, reviewer,
                                                                                                    orchestrator):
    run = run_as(app, owner, orchestrator, reviewer)
    reads(run, account["infra"], 5, "pulls")  # restricted, while it was
    hub.find(104)["private"], hub.find(104)["visibility"] = False, "public"  # on GitHub, before any sync: GitHub's answer says it
    refused = comment(run, account["infra"], number=5)
    assert error(refused) == (403, "level") and "example-org/infra is standard (GitHub says it is now)" in refused.text
    ended(orchestrator, run)
    sync(owner.app, account["id"])  # then a run that read nothing private writes to a public repository as any agent does
    assert comment(run_as(app, owner, orchestrator, reviewer), account["infra"], "Again.", number=5).status_code == 202


def test_a_run_writes_at_its_level_or_above_and_a_repository_made_private_is_written_up_to(app, owner, account, hub, orchestrator, conn):
    keeper = new(app, owner, "keeper", ["read", "write"], act(account, "notes", "site"))
    run = run_as(app, owner, orchestrator, keeper)
    reads(run, account["notes"], 3)  # notes: restricted
    assert comment(run, account["notes"], number=3).status_code == 202  # restricted, at its level
    assert error(comment(run, account["site"])) == (403, "level")  # public
    ended(orchestrator, run)
    tick_only_me(owner, account)  # notes private: keeper reads it, so it's private now
    run = run_as(app, owner, orchestrator, keeper)
    reads(run, account["notes"], 3)
    assert comment(run, account["notes"], number=4).status_code == 202  # private, at its level
    infra = new(app, owner, "infra-keeper", ["read", "write"], act(account, "notes", "infra"))
    infra_run = run_as(app, owner, orchestrator, infra)
    reads(infra_run, account["notes"], 3)
    assert error(comment(infra_run, account["infra"], number=5)) == (403, "level")
    assert logged(conn)[-1]["reason"].startswith("level: infra-keeper read octo-owner/notes, a private repository, so it writes only to private")
    poster = new(app, owner, "poster", ["write"], act(account, "site"))
    hub.find(102)["private"], hub.find(102)["visibility"] = True, "private"  # made private on GitHub, not synced yet
    posting = run_as(app, owner, orchestrator, poster)
    assert comment(posting, account["site"]).status_code == 202  # a standard run writes up
    level = conn.execute("SELECT level, level_why FROM agent_run WHERE id = ?", (posting.run_id,)).fetchone()
    assert tuple(level) == (1, "octo-owner/site, a restricted repository")  # GitHub was asked: what it says is a read (ADR 0066)


def test_an_act_on_a_repository_github_now_says_is_above_the_agents_clearance_is_refused_and_raises_nothing(app, owner, account, hub,
                                                                                                           orchestrator, conn):
    """As a read of it is (github_read): GitHub's answer of the moment decides; above the agent's clearance the act is
    `403 clearance`, nothing posted or held, and the run isn't raised above its clearance."""
    poster = new(app, owner, "poster", ["write"], act(account, "site"), clearance="standard")
    run = run_as(app, owner, orchestrator, poster)
    hub.find(102)["private"], hub.find(102)["visibility"] = True, "private"  # on GitHub, not synced yet
    refused = comment(run, account["site"])
    assert error(refused) == (403, "clearance")
    assert refused.json()["error"]["message"] == ("GitHub says octo-owner/site is restricted now, and poster's clearance is standard."
                                                   " Nothing was done")
    assert writes(hub) == [] and owner.get(OUTBOX).json()["drafts"] == []
    assert tuple(conn.execute("SELECT level, level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()) == (0, None)
    assert logged(conn)[-1]["action"] == "refused" and logged(conn)[-1]["reason"].startswith("clearance: GitHub says")


# --- Post: the checks again, against the row -------------------------------------------------------------------------


def held_one(owner) -> dict:
    [d] = owner.get(OUTBOX).json()["drafts"]
    return d


def test_post_checks_the_stop_the_pause_the_grant_and_the_login_again_and_says_it_cant_post_yet(owner, account, hub, poster):
    comment(poster, account["site"])
    d = held_one(owner)
    owner.patch(f"{UI}/gateway/stop", json={"stopped": True})
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "gateway_stopped")
    owner.patch(f"{UI}/gateway/stop", json={"stopped": False})
    owner.patch(f"{AGENTS}/{poster.id}", json={"state": "paused"})
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "agent_paused")
    owner.patch(f"{AGENTS}/{poster.id}", json={"state": "enabled", "github_grants": read(account, "site")})
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "no_grant")
    owner.patch(f"{AGENTS}/{poster.id}", json={"github_grants": act(account, "site")})
    hub.tokens[OWNER_TOKEN] = "octo-other"  # the token is another account's now
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (502, "github_refused")
    hub.tokens[OWNER_TOKEN] = "octo-owner"
    assert held_one(owner)["status"] == "held" and writes(hub) == []
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "sent" and len(writes(hub)) == 1


def test_a_held_action_is_refused_on_post_once_a_private_vault_grant_is_added_or_its_repository_made_public(app, owner, account, hub, reviewer,
                                                                                                              orchestrator, conn):
    run = run_as(app, owner, orchestrator, reviewer)
    assert comment(run, account["infra"], number=5).status_code == 202
    d = held_one(owner)
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}).status_code == 200
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "level")  # a private vault: above infra
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": []}).status_code == 200
    hub.find(104)["private"], hub.find(104)["visibility"] = False, "public"
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "level")  # standard now: below the row's level


def test_a_repository_made_private_after_its_held_is_posted_to_and_own_made_public_is_refused_on_post(app, owner, account, hub, poster, orchestrator):
    comment(poster, account["site"])
    d = held_one(owner)
    hub.find(102)["private"], hub.find(102)["visibility"] = True, "private"
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "sent"  # standard text, written up
    keeper = new(app, owner, "keeper", ["read", "write"], act(account, "notes"))
    tick_only_me(owner, account)
    assert comment(run_as(app, owner, orchestrator, keeper), account["notes"], number=3).status_code == 202
    d = held_one(owner)
    hub.find(101)["private"], hub.find(101)["visibility"] = False, "public"  # own made public since: the row's level refuses it
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "level")


def test_discard_drops_a_held_action_even_while_its_sending_and_logs_it(owner, account, poster, conn):
    comment(poster, account["site"])
    d = held_one(owner)
    with conn:
        conn.execute("UPDATE outbox SET status = 'sending' WHERE id = ?", (d["id"],))
    assert owner.get(OUTBOX).json()["held"] == 0  # being sent: no badge, still listed
    assert owner.post(f"{OUTBOX}/{d['id']}/discard").json()["status"] == "discarded"
    assert [(e["action"], e["by"], e["kind"], e["repo_id"]) for e in owner.get(f"{UI}/gateway/log").json()["log"]][:1] == [("discarded", "me", COMMENT, "102")]


FRESH = github_act._fresh


def during_githubs_answer(monkeypatch, change) -> None:
    """`change` happens while loam waits for GitHub's answer, between the first decision and the one that decides (each call
    replaces the change before it)."""
    real = FRESH

    def meanwhile(*args):
        change()
        return real(*args)

    monkeypatch.setattr(github_act, "_fresh", meanwhile)


def test_the_deciding_write_judges_the_agent_as_it_is_after_githubs_answer(owner, account, hub, poster, monkeypatch):
    """4c-i's security review: paused, narrowed or deleted while GitHub answers, it's refused, never held as before."""
    during_githubs_answer(monkeypatch, lambda: owner.patch(f"{AGENTS}/{poster.id}", json={"state": "paused"}))
    assert error(comment(poster, account["site"])) == (403, "agent_paused")
    during_githubs_answer(monkeypatch, lambda: owner.patch(f"{AGENTS}/{poster.id}", json={"state": "enabled", "github_grants": read(account, "site")}))
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"state": "enabled"}).status_code == 200
    assert error(comment(poster, account["site"], "Narrowed.")) == (403, "no_grant")
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"github_grants": act(account, "site")}).status_code == 200
    during_githubs_answer(monkeypatch, lambda: owner.delete(f"{AGENTS}/{poster.id}"))
    assert comment(poster, account["site"], "Gone.").status_code in (401, 404)  # deleted: its token or the write refuses it
    assert owner.get(OUTBOX).json()["drafts"] == [] and writes(hub) == []


def test_post_judges_the_agent_as_it_is_after_githubs_answer(app, owner, account, hub, reviewer, orchestrator, conn, monkeypatch):
    run = run_as(app, owner, orchestrator, reviewer)
    assert comment(run, account["infra"], number=5).status_code == 202
    d = held_one(owner)
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    during_githubs_answer(monkeypatch, lambda: owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}))
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "level")  # private, by the time it would post
    during_githubs_answer(monkeypatch, lambda: owner.delete(f"{AGENTS}/{reviewer.id}"))
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": []}).status_code == 200
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (409, "agent_deleted")
    assert held_one(owner)["status"] == "held" and writes(hub) == []


def test_a_held_rows_own_level_refuses_it_on_post_once_the_agent_and_the_repository_no_longer_would(app, owner, account, hub, orchestrator, conn):
    """4c-i's security review: an agent holds a comment to its private repository; the run ends, the repository is made
    public and synced, and the agent reads nothing above standard any more. Only the row's `level` says what the text may
    carry: Post refuses it."""
    tick_only_me(owner, account)
    keeper = new(app, owner, "keeper", ["assigned", "write"], act(account, "notes"))
    persona = new(app, owner, "persona", ["read", "write"])
    g = goal(owner, title="Plan the notes", assignee_id=keeper.id)
    assert persona.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "The Acme merger closes on Friday"}).status_code == 201
    run = run_as(app, owner, orchestrator, keeper)
    assert run.get(f"{API}/goals/{g['id']}/comments").status_code == 200  # handed over
    reads(run, account["notes"], 3)
    assert comment(run, account["notes"], "The merger closes on Friday.", number=3).status_code == 202  # own: held for you
    assert conn.execute("SELECT level FROM outbox").fetchone()[0] == 2  # the run's: notes are private
    ended(orchestrator, run)
    hub.find(101)["private"], hub.find(101)["visibility"] = False, "public"
    sync(owner.app, account["id"])
    assert conn.execute("SELECT level FROM integration_source WHERE id = ?", (account["notes"],)).fetchone()[0] == "restricted"
    refused = owner.post(f"{OUTBOX}/{held_one(owner)['id']}/send")
    assert error(refused) == (409, "level") and "data earlier in the run that wrote it, so it writes only to private" in refused.text


# --- what never leaks -------------------------------------------------------------------------------------------------


def test_the_token_is_in_no_answer_no_log_and_no_held_row(app, owner, account, hub, poster, conn):
    answers = [comment(poster, account["site"]).text, comment(poster, account["site"]).text, owner.get(OUTBOX).text, owner.get(f"{UI}/gateway/log").text]
    allowed_always(owner, poster, account["site"])
    answers.append(comment(poster, account["site"], "Posted.").text)  # the write paths too: posted, refused, unknown
    hub.permissions = "issues=write"
    answers.append(comment(poster, account["site"], "Refused.").text)
    hub.permissions, hub.write_fails = None, "timeout"
    answers.append(comment(poster, account["site"], "Unknown.").text)
    answers += [owner.post(f"{OUTBOX}/{d['id']}/send").text for d in owner.get(OUTBOX).json()["drafts"]]  # unknown on Post too
    answers += [owner.get(OUTBOX).text, owner.get(f"{UI}/gateway/log").text]
    hub.write_fails = None
    hub.tokens[OWNER_TOKEN] = "octo-other"
    answers.append(comment(poster, account["site"], "Other.").text)
    dumped = json.dumps([dict(r) for t in ("outbox", "gateway_log") for r in conn.execute(f"SELECT * FROM {t}")])
    assert all(OWNER_TOKEN not in a for a in answers) and OWNER_TOKEN not in dumped


def test_a_new_login_or_token_forgets_the_etags_so_a_304_cant_keep_a_class_made_for_the_one_before(owner, account, conn):
    assert conn.execute("SELECT count(*) FROM integration_source WHERE integration_id = ? AND http_validator <> ''", (account["id"],)).fetchone()[0] == 3
    r = owner.patch(f"{INT}/{account['id']}", json={"config": {"login": "octo-other"}, "code": owner.code()})
    assert r.status_code == 200, r.text
    assert conn.execute("SELECT count(*) FROM integration_source WHERE integration_id = ? AND http_validator IS NOT NULL", (account["id"],)).fetchone()[0] == 0


# --- posting (4c-ii): exactly one request, its failures, and Post -------------------------------------------------------


def posted(hub) -> list:
    return [r for r in hub.requests if r.method == "POST"]


def test_a_direct_plain_comment_is_exactly_one_post_logged_sent_with_its_url(owner, account, hub, poster, conn):
    allowed_always(owner, poster, account["site"])
    r = comment(poster, account["site"], "Looks right to me.")
    assert r.status_code == 200 and r.json() == {"status": "posted", "url": "https://github.com/octo-owner/site/issues/7#issuecomment-5150"}, r.text
    [sent] = posted(hub)
    assert (sent.url.path, json.loads(sent.content)) == ("/repositories/102/issues/7/comments", {"body": "Looks right to me."})
    assert sent.headers["authorization"] == f"Bearer {OWNER_TOKEN}" and sent.url.host == "api.github.com"
    assert hub.lists[(102, 7, "comments")][-1]["body"] == "Looks right to me."
    [entry] = owner.get(f"{UI}/gateway/log").json()["log"]
    assert {k: entry[k] for k in ("action", "repo_id", "kind", "result", "to")} == {
        "action": "sent", "repo_id": "102", "kind": COMMENT, "result": "https://github.com/octo-owner/site/issues/7#issuecomment-5150",
        "to": ["octo-owner/site#7"]}
    assert owner.get(OUTBOX).json()["drafts"] == []
    hub.elsewhere = True  # an answer that points outside the repository: posted, and loam keeps no URL
    assert comment(poster, account["site"], "Another.").json() == {"status": "posted", "url": None}


def test_a_restricted_run_posts_to_a_shared_repository(app, owner, account, hub, reviewer, orchestrator, conn):
    allowed_always(owner, reviewer, account["infra"])
    run = run_as(app, owner, orchestrator, reviewer)
    assert comment(run, account["infra"], number=5).json()["status"] == "posted"
    assert [r.url.path for r in posted(hub)] == ["/repositories/104/issues/5/comments"]
    assert logged(conn)[-1]["reason"] == "allowed always: comment on an issue or a pull request" and logged(conn)[-1]["run_id"] == run.run_id


def test_post_posts_a_held_one_once_and_only_while_the_agent_is_at_or_below_the_repositorys_level(app, owner, account, hub, reviewer, orchestrator,
                                                                                                    conn):
    run = run_as(app, owner, orchestrator, reviewer)
    comment(run, account["infra"], "First.", number=5)
    comment(run, account["infra"], "Second.", number=5)
    first, second = owner.get(OUTBOX).json()["drafts"]
    r = owner.post(f"{OUTBOX}/{first['id']}/send")
    assert r.status_code == 200 and r.json()["status"] == "sent", r.text
    assert [json.loads(p.content)["body"] for p in posted(hub)] == ["First."]
    assert error(owner.post(f"{OUTBOX}/{first['id']}/send")) == (409, "decided")  # never twice
    approved = owner.get(f"{UI}/gateway/log").json()["log"][0]
    assert (approved["action"], approved["by"], approved["reason"], approved["run_id"]) == ("approved", "me", "allowed once", run.run_id)
    assert approved["result"].startswith("https://github.com/example-org/infra/issues/5#issuecomment-")
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}).status_code == 200
    assert error(owner.post(f"{OUTBOX}/{second['id']}/send")) == (409, "level") and len(posted(hub)) == 1


def test_a_definite_403_fails_with_the_permission_githubs_header_names_and_nothing_is_held(owner, account, hub, poster, conn):
    allowed_always(owner, poster, account["site"])
    hub.permissions = "pull_requests=write; issues=write"
    r = comment(poster, account["site"])
    assert error(r) == (403, "github_permission")
    assert r.json()["error"]["message"] == (
        "GitHub refused (HTTP 403): octo-owner's token may not do this on octo-owner/site. It needs Pull requests: Read and write, or Issues:"
        " Read and write: edit the token at github.com/settings/personal-access-tokens (an organization may have to approve it again)."
        " GitHub said: Resource not accessible by personal access token")
    assert logged(conn)[-1]["action"] == "failed" and owner.get(OUTBOX).json()["drafts"] == []
    assert comment(poster, account["site"]).status_code == 403  # failed ones don't count: it may send it again, corrected or not
    hub.permissions = None
    hub.locked.add((102, 7))
    locked = comment(poster, account["site"])
    assert error(locked) == (403, "github_permission") and "Unable to create comment because issue is locked" in locked.text
    assert error(comment(poster, account["site"], number=99)) == (404, "not_found")  # GitHub has no #99


@pytest.mark.parametrize("fails", ["timeout", "secondary", 502])
def test_an_outcome_loam_cant_know_is_held_for_you_and_its_retry_is_a_duplicate(owner, account, hub, poster, conn, fails, monkeypatch):
    allowed_always(owner, poster, account["site"])
    hub.write_fails = fails
    r = comment(poster, account["site"])
    assert r.status_code == 202 and r.json()["reason"] == "GitHub didn't answer for sure: it may have posted it. Your owner decides", r.text
    assert len(posted(hub)) == 1  # sent once, never again by loam
    d = held_one(owner)
    assert d["error"] and d["reason"] == r.json()["reason"] and logged(conn)[-1]["action"] == "held"
    assert error(comment(poster, account["site"])) == (409, "duplicate") and len(posted(hub)) == 1
    real = gateway._now
    monkeypatch.setattr(gateway, "_now", lambda: real() + timedelta(minutes=61))  # its hour over: still waiting, still a duplicate
    assert error(comment(poster, account["site"])) == (409, "duplicate") and len(posted(hub)) == 1
    monkeypatch.setattr(gateway, "_now", real)
    assert held_one(owner)["github"]["may_have_posted"] is True
    unknown = owner.post(f"{OUTBOX}/{d['id']}/send")  # on Post too: it stays held, with words to look first
    assert error(unknown) == (503, "github_unavailable") and "look on GitHub before you allow it again" in unknown.text
    assert held_one(owner)["status"] == "held" and "look on GitHub" in held_one(owner)["error"]
    hub.write_fails, hub.permissions = None, "issues=write"  # then a definite refusal: its words replace the error, not the warning
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (403, "github_permission")
    assert "may not do this" in held_one(owner)["error"] and held_one(owner)["github"]["may_have_posted"] is True
    hub.permissions = None
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "sent" and len(posted(hub)) == 4


def test_may_have_posted_sticks_once_a_post_had_no_sure_answer_whatever_a_later_failure_says(owner, account, hub, poster):
    comment(poster, account["site"])  # held: not direct
    d = held_one(owner)
    assert d["github"]["may_have_posted"] is False
    hub.write_fails = "timeout"
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (503, "github_unavailable")
    assert held_one(owner)["github"]["may_have_posted"] is True
    hub.write_fails, hub.permissions = None, "issues=write"
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (403, "github_permission")
    again = held_one(owner)
    assert "may not do this" in again["error"] and "may have posted" not in again["error"] and again["github"]["may_have_posted"] is True


def test_a_post_that_finishes_after_a_discard_leaves_it_discarded_and_logs_it_went(owner, account, hub, poster, conn, monkeypatch):
    comment(poster, account["site"])
    d = held_one(owner)
    real = github_act.post

    def meanwhile(*args):
        assert owner.post(f"{OUTBOX}/{d['id']}/discard").json()["status"] == "discarded"
        return real(*args)

    monkeypatch.setattr(github_act, "post", meanwhile)
    assert owner.post(f"{OUTBOX}/{d['id']}/send").json()["status"] == "discarded"
    assert len(posted(hub)) == 1 and [e["action"] for e in owner.get(f"{UI}/gateway/log").json()["log"]][:2] == ["approved", "discarded"]


def test_a_redirect_on_a_write_fails_and_is_never_followed(owner, account, hub, poster):
    allowed_always(owner, poster, account["site"])
    hub.write_fails = 301
    assert error(comment(poster, account["site"])) == (502, "github_refused")
    assert len(posted(hub)) == 1 and all(r.url.host == "api.github.com" for r in hub.requests)


def test_a_write_off_the_list_fails_loudly_logs_no_send_and_leaves_no_row_sending(owner, account, hub, poster, conn, monkeypatch, caplog):
    comment(poster, account["site"], "Held first.")
    d = held_one(owner)
    allowed_always(owner, poster, account["site"])
    monkeypatch.setattr(github, "ALLOWED", {"GET": github.READS})  # as if the comment's entry were missing: loam's bug
    assert error(comment(poster, account["site"])) == (500, "unlisted") and logged(conn)[-1]["action"] == "failed"
    assert error(owner.post(f"{OUTBOX}/{d['id']}/send")) == (500, "unlisted") and held_one(owner)["status"] == "held"
    assert posted(hub) == [] and "refused by the allowlist" in caplog.text


def test_a_posted_url_is_kept_only_when_it_points_into_the_repository(owner, account, hub, poster):
    allowed_always(owner, poster, account["site"])
    hub.elsewhere = "https://github.com/octo-owner/site/../../octo-friend/garden"
    assert comment(poster, account["site"]).json() == {"status": "posted", "url": None}


def test_failed_writes_count_toward_the_accounts_hour_so_a_loop_on_a_refusal_cant_hammer_github(owner, account, hub, poster, conn):
    allowed_always(owner, poster, account["site"])
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"max_sends_per_hour": 100}).status_code == 200
    hub.permissions = "issues=write"
    for i in range(ACCOUNT_PER_HOUR):
        assert error(comment(poster, account["site"], f"Try {i}.")) == (403, "github_permission")
    capped = comment(poster, account["site"], "Once more.")
    assert error(capped) == (429, "rate_limited") and f"on Personal on GitHub reached {ACCOUNT_PER_HOUR} in the last hour" in capped.text
    assert len(posted(hub)) == ACCOUNT_PER_HOUR


# --- the allowlist, on the path sent --------------------------------------------------------------------------------------


def test_the_allowlist_is_any_write_under_a_repositorys_id_and_nothing_else():
    """Writes follow the token, under /repositories/{id} only, on the reads' guard."""
    assert set(github.ALLOWED) == {"GET", "POST", "PATCH", "PUT", "DELETE"}
    assert github.ALLOWED["GET"] == github.READS
    for method, path in (("POST", "/repositories/104/issues/5/comments"), ("PATCH", "/repositories/104/issues/5"),
                         ("PUT", "/repositories/104/issues/5/lock"), ("PUT", "/repositories/104/pulls/5/merge"),
                         ("DELETE", "/repositories/104/git/refs/heads/a/b"), ("PATCH", "/repositories/104")):
        github.allowed(method, path)
    for method, path in (("POST", "/repositories/104/issues/5/comments/"), ("GET", "/repos/octo-owner/notes/issues/5/comments/1"),
                         ("PUT", "/repos/octo-owner/notes/contents/a"), ("POST", "/user/repos"), ("DELETE", "/repositories/104/contents/%2E%2E"),
                         ("PATCH", "/repositories/104/contents/a%2F..%2F..%2F105"), ("HEAD", "/repositories/104")):
        with pytest.raises(github.Unlisted):
            github.allowed(method, path)


@pytest.mark.parametrize("path", ["/repositories/104/issues/./5/comments", "/repositories/104/issues/5/../5/comments", "/repositories/104/x/../issues/5/comments",
                                  "/repositories/104/issues/5/comments#x", "/repositories/104/issues/5/comments?x=1"])
def test_a_path_httpx_would_normalize_is_unlisted_even_when_it_would_match(path):
    with pytest.raises(github.Unlisted):
        github.allowed("POST", path)


def test_a_write_to_a_path_off_the_list_is_never_sent(account, hub, app, conn):
    from loam.integrations import engine, store
    api = github.Api(engine.make_ctx(app.state.integrations, store.get_integration(conn, account["id"]), []))
    asked = len(hub.requests)
    with pytest.raises(github.Unlisted):
        api.write("POST", "/repositories/104/issues/5/../../../user/repos", {"name": "x"})
    with pytest.raises(github.Unlisted):
        api.write("PATCH", "/repos/octo-owner/notes/issues/5", {"state": "closed"})
    assert len(hub.requests) == asked


def test_the_raw_path_check_refuses_what_httpx_would_send_otherwise_even_under_a_permissive_pattern(monkeypatch):
    monkeypatch.setattr(github, "ALLOWED", {"POST": (re.compile(r"/x/[A-Za-z0-9._~% /-]+"),)})
    github.allowed("POST", "/x/a%2Fb")
    for path in ("/x/..", "/x/.", "/x/a/./b", "/x/a/../b", "/x/a b"):
        with pytest.raises(github.Unlisted):
            github.allowed("POST", path)


def test_the_permissions_words_read_githubs_header_or_say_the_actions_own():
    import httpx
    said = lambda h: github.needs(httpx.Response(403, headers=h), "Issues: Read and write")  # noqa: E731
    assert said({"X-Accepted-GitHub-Permissions": "contents=read"}) == "Contents: Read-only"
    assert said({"X-Accepted-GitHub-Permissions": "issues=write, metadata=read; pull_requests=write"}) == (
        "Issues: Read and write and Metadata: Read-only, or Pull requests: Read and write")
    assert said({}) == "Issues: Read and write"
    long = said({"X-Accepted-GitHub-Permissions": "; ".join(f"p{i}=write" for i in range(100))})
    assert len(long) == 200 and long.endswith("…")  # GitHub's header, never a page of it


# --- the check by hand: loam github act-check, against a fake of its one repository -----------------------------------


class CheckRepo:
    """octo-owner/loam-act-check as the check finds it: public, id 301, pull request #1 of two commits. Records every
    request, and what's left of what the check made (comments, labels, the lock, line comments)."""

    def __init__(self, missing: bool = False):
        self.missing, self.requests, self.comments, self.labels, self.review_comments = missing, [], {}, {"bug"}, {}
        self.issue_labels: list[str] = []
        self.locked = False
        self.ids = itertools.count(901)
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        from urllib.parse import unquote
        self.requests.append(request)
        if request.headers.get("authorization") != f"Bearer {OWNER_TOKEN}":
            return httpx.Response(401)
        m, path = request.method, request.url.raw_path.decode().split("?")[0]
        body = json.loads(request.content) if request.content else {}
        repo, under = "/repos/octo-owner/loam-act-check", "/repositories/301"
        routes = {
            ("GET", "/user"): lambda: (200, {"login": "octo-owner"}),
            ("GET", repo): lambda: (404, {"message": "Not Found"}) if self.missing else (200, {"id": 301, "private": False, "owner": {"login": "octo-owner"}}),
            ("GET", f"{repo}/pulls"): lambda: (200, [{"number": 1}]),
            ("GET", f"{under}/pulls/1"): lambda: (200, {"commits": 2, "head": {"sha": "h" * 40}}),
            ("GET", f"{under}/hooks"): lambda: (403, {"message": "Resource not accessible by personal access token"}),
            ("GET", f"{repo}/issues"): lambda: (200, []),
            ("POST", f"{under}/issues"): lambda: (201, {"number": 2}),
            ("PATCH", f"{under}/issues/2"): lambda: (200, {}),
            ("PUT", f"{under}/issues/2/lock"): lambda: setattr(self, "locked", True) or (204, None),
            ("DELETE", f"{under}/issues/2/lock"): lambda: setattr(self, "locked", False) or (204, None),
            ("GET", f"{repo}/issues/1/timeline"): lambda: (200, [{"event": "cross-referenced", "source": {"issue": {"number": 2}}}]),
            ("POST", f"{under}/issues/2/labels"): lambda: self.issue_labels.extend(body["labels"]) or (200, []),
            ("POST", f"{repo}/labels"): lambda: self.labels.add(body["name"]) or (201, {}),
            ("GET", f"{under}/issues/2"): lambda: (200, {"labels": [{"name": n} for n in self.issue_labels]}),
            ("GET", f"{under}/pulls/1/commits"): lambda: (200, [{"sha": "f" * 40}, {"sha": "h" * 40}]),
            ("GET", f"{under}/pulls/1/files"): lambda: (200, [{"filename": "notes.md", "patch": "@@ -1,3 +1,4 @@\n same\n-old\n+new\n+newer\n same"}]),
            ("GET", "/user/repos"): lambda: (200, [{"full_name": "octo-owner/garden-fork", "fork": True}]),
        }
        if (m, path) in routes:
            status, answer = routes[(m, path)]()
        elif m == "POST" and (c := re.fullmatch(rf"{under}/issues/([12])/comments", path)):
            status, answer = (403, {"message": "Unable to create comment because issue is locked."}) if self.locked and c[1] == "2" else (201, {"id": next(self.ids)})
            if status == 201:
                self.comments[answer["id"]] = body["body"]
        elif m == "DELETE" and (c := re.fullmatch(rf"{under}/issues/comments/([0-9]+)", path)):
            status, answer = (204, None) if self.comments.pop(int(c[1]), None) else (404, {})
        elif m == "GET" and (c := re.fullmatch(rf"{under}/labels/(.+)", path)):
            status, answer = (200, {}) if unquote(c[1]) in self.labels else (404, {"message": "Not Found"})
        elif m == "DELETE" and (c := re.fullmatch(rf"{under}/issues/2/labels/(.+)", path)):
            self.issue_labels = [n for n in self.issue_labels if n != unquote(c[1])]
            status, answer = 200, []
        elif m == "DELETE" and (c := re.fullmatch(rf"{repo}/labels/(.+)", path)):
            self.labels.discard(unquote(c[1]))
            status, answer = 204, None
        elif m == "POST" and path == f"{under}/pulls/1/reviews":
            rid = next(self.ids)
            self.review_comments[rid] = [{"id": rid * 10 + i, "position": None if body["commit_id"] != "h" * 40 else 1} for i, _ in enumerate(body["comments"])]
            status, answer = 200, {"id": rid}
        elif m == "GET" and (c := re.fullmatch(rf"{under}/pulls/1/reviews/([0-9]+)/comments", path)):
            status, answer = 200, self.review_comments.get(int(c[1]), [])
        elif m == "DELETE" and (c := re.fullmatch(rf"{under}/pulls/comments/([0-9]+)", path)):
            for kept in self.review_comments.values():
                kept[:] = [x for x in kept if x["id"] != int(c[1])]
            status, answer = 204, None
        elif m == "PUT" and re.fullmatch(rf"{under}/pulls/1/reviews/[0-9]+", path):
            status, answer = 200, {}
        else:
            status, answer = 404, {"message": f"the check's fake has no {m} {path}"}
        headers = {"X-Accepted-GitHub-Permissions": "repository_hooks=read"} if path == f"{under}/hooks" else {}
        return httpx.Response(status, json=answer, headers=headers) if answer is not None else httpx.Response(status, headers=headers)


def test_the_check_by_hand_reports_each_answer_on_its_one_repository_cleans_up_and_never_shows_the_token(settings, account, hub, conn, monkeypatch):
    fake, lines = CheckRepo(), []
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OWNER_TOKEN)
    assert cli.github_act_check(conn, settings, "octo-owner", lines.append, transport=fake.transport, pause=lambda: None) == 0, lines
    text = "\n".join(lines)
    assert OWNER_TOKEN not in text
    verdicts = [line.split()[0:2] for line in lines if line.split()[0] in ("PASS", "FAIL", "NOT")]
    assert [v for v, _ in verdicts] == ["PASS"] * 9 + ["NOT"], text
    assert "X-Accepted-GitHub-Permissions: 'repository_hooks=read'" in text and "'Unable to create comment because issue is locked.'" in text
    assert "GitHub did not create it" in text and "taken, marked outdated" in text and "octo-owner/garden-fork" in text
    assert lines[-1] == "done: 9 pass, 0 fail, 1 not seen"
    paths = {r.url.raw_path.decode().split("?")[0] for r in fake.requests}
    assert all(p in ("/user", "/user/repos") or p.startswith(("/repos/octo-owner/loam-act-check", "/repositories/301/")) for p in paths), paths
    assert fake.comments == {} and fake.labels == {"bug"} and not fake.locked and all(not c for c in fake.review_comments.values())  # cleaned up
    assert "/repositories/301/issues/1/comments" in paths  # the comment by id


def test_the_check_says_how_to_make_its_repository_and_refuses_an_account_loam_doesnt_have(settings, account, hub, conn, monkeypatch):
    lines = []
    monkeypatch.setenv("GITHUB_OCTO_OWNER_TOKEN", OWNER_TOKEN)
    fake = CheckRepo(missing=True)
    assert cli.github_act_check(conn, settings, "octo-owner", lines.append, transport=fake.transport) == 1
    assert "Make it once on github.com: a new public repository loam-act-check" in lines[-1]
    assert [r.method for r in fake.requests] == ["GET", "GET"]  # it wrote nothing
    assert cli.github_act_check(conn, settings, "octo-other", lines.append, transport=fake.transport) == 1
    assert lines[-1] == "error: no GitHub account octo-other in loam (it has octo-owner)"
