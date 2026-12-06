"""Agents review pull requests through loam's policy (4e, ADR 0063, loam.github_act): every review held,
`direct` or not; one request with its event, `commit_id` and line comments; the head checked when it's asked (`409
changed`) and the head and base again on Post (`409 stale`), since GitHub itself takes a review of a commit that isn't
the head (the check by hand); each line comment on a line of the diff (`422 not_in_diff`); an Approve posted only
with your fresh code; suggestion blocks held however GitHub renders them; the isolation rule, the limits, duplicates and
the token as for a comment. Against tests/fake_github_api.py, which takes a review of any commit, as GitHub does."""

import json

import pytest

from fake_github_api import OWNER_TOKEN
from test_github_act import FACTS, OUTBOX, error, held_one, logged, poster, reviewer, allowed_always, writes  # noqa: F401  (fixtures)
from test_github_act import reads as read_first
from test_github_issues_labels import add
from test_github_read import AGENTS, API, SHA, UI, account, conn, hub  # noqa: F401  (fixtures)
from test_isolation import new
from test_mcp import goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from loam import db, github_act
from loam.github_act import ACCOUNT_PER_HOUR, Facts, decide, diff_lines, holds
from loam.integrations import github

# notes.md, changed in two hunks: line 2 replaced by two (one removed, two added), and one added after line 20.
PATCH = "@@ -1,4 +1,5 @@\n one\n-two\n+deux\n+zwei\n three\n four\n@@ -20,2 +21,3 @@ def later():\n twenty\n+new\n twentyone\n\\ No newline at end of file"
RIGHT = {"path": "notes.md", "line": 3, "side": "RIGHT", "body": "Why two lines here?"}
LEFT = {"path": "notes.md", "line": 2, "side": "LEFT", "body": "This one was fine."}
RANGE = {"path": "notes.md", "start_line": 2, "line": 3, "side": "RIGHT", "body": "These two read as one."}
INFRA = "a" * 40  # example-org/infra#5's head (fake_github_api's default)


def review(agent, repo_id: int, event: str = "COMMENT", body: str = "Two notes, inline.", comments=(RIGHT,), number: int = 7,
           commit_id: str = SHA):
    return agent.post(f"{API}/github/repos/{repo_id}/pulls/{number}/reviews",
                      json={"commit_id": commit_id, "event": event, "body": body, "comments": list(comments)})


def reads(hub, since: int) -> list[str]:
    return [r.url.path for r in hub.requests[since:]]


@pytest.fixture(autouse=True)
def patched(hub, account):
    hub.files(102, 7, {"notes.md": PATCH, "logo.png": None})
    hub.files(104, 5, {"notes.md": PATCH})


@pytest.fixture
def direct(owner, account, poster):
    """poster, its comments allowed always on octo-owner/site (a Posts without asking tick, migrated): a review is another
    kind, held for that."""
    allowed_always(owner, poster, account["site"])
    return poster


REVIEW = "review a pull request (comment or request changes)"
UNALLOWED = f"poster isn't allowed always to {REVIEW} on octo-owner/site"
APPROVE_KIND = "POST /pulls/{number}/reviews {event: APPROVE}"  # an approval: its own kind


def post(owner, draft_id: int, code: str | None = None, always: bool = False):
    return owner.post(f"{OUTBOX}/{draft_id}/send", json=({} if code is None else {"code": code}) | ({"always": True} if always else {}))


# --- pure: the policy, the lines of a patch, what a text holds for ----------------------------------------------------------


def test_a_moved_head_is_changed_when_asked_and_stale_on_post_after_the_taint_and_before_the_lines_and_the_loop():
    d = lambda **c: decide(Facts(**{**FACTS.__dict__, **c}))  # noqa: E731
    moved = "octo-owner/site#7 has new commits since the agent reviewed ccccccc"
    assert (d(moved=moved).status, d(moved=moved).code, d(moved=moved).reason) == (
        409, "changed", f"{moved}: read it again (get_github_pull_request) and review its head")
    assert (d(moved=moved, posting=True).code, d(moved=moved, posting=True).reason) == ("stale", f"{moved}: Refuse it and ask for a new review")
    assert d(moved=moved, acting=1, why="all goals").code == "level"  # the level first
    assert d(moved=moved, off_diff=("notes.md:9",), duplicate=True).code == "changed"
    off = d(off_diff=("notes.md:9", "notes.md:1 (old)"), duplicate=True)
    assert (off.status, off.code) == (422, "not_in_diff") and off.reason.startswith("Not on a line of octo-owner/site's pull request diff: notes.md:9,"
                                                                                    " notes.md:1 (old). Comment only on lines")
    assert d(off_diff=tuple(f"a:{i}" for i in range(7))).reason.count("a:") == 5 and "and 2 more" in d(off_diff=tuple(f"a:{i}" for i in range(7))).reason


def test_a_review_holds_for_its_texts_together_whatever_its_event():
    """A review is a held write of its kind like any other (Allow always lifts that); its texts hold whatever."""
    site = "octo-owner/site"
    act = lambda event, *bodies: {"kind": "review", "event": event, "comments": [{"body": b} for b in bodies]}  # noqa: E731
    assert github_act.held_for(act("COMMENT"), "Plain.", site) == []
    assert github_act.held_for(act("APPROVE"), "", site) == []
    assert github_act.held_for(act("REQUEST_CHANGES", "Plain."), "Plain.", site) == []
    assert github_act.held_for(act("COMMENT", "cc @octo-friend", "```suggestion\nx\n```"), "Plain.", site) == [
        "a suggestion block: one click on GitHub commits it", "an @mention: @octo-friend"]  # each line comment's
    assert "longer than 20,000 characters" in github_act.held_for(act("COMMENT", "x" * 10_000, "x" * 9_000), "x" * 1_001, site)[-1]  # together


@pytest.mark.parametrize("text", [
    "```suggestion\nnew\n```",
    "   ```suggestion\nnew\n```",  # indented
    "- ```suggestion\n  new\n  ```",  # in a list item
    "* ```suggestion",
    "+ ```suggestion",
    "1. ```suggestion",
    "12) ```suggestion",
    "- > ```suggestion",  # a quote in a list
    "> ```suggestion\n> new\n> ```",  # in a blockquote
    "> > ```suggestion",
    "> - ```suggestion",
    "~~~suggestion\nnew\n~~~",
    "````suggestion\nnew\n````",  # more than three backticks
    "~~~~~ suggestion",
    "```Suggestion",
    "```suggestion:-0+1",
    "Here:\r```suggestion\rnew\r```",  # a lone \r ends a line, as in CommonMark
    "Here:\r\n```suggestion",
    "&#96;&#96;&#96;suggestion",  # as GitHub renders its entities
])
def test_a_suggestion_block_is_held_however_github_renders_it(text):
    assert "a suggestion block: one click on GitHub commits it" in holds(text, "octo-owner/site")


def test_the_lines_of_a_patch_by_side_and_hunk():
    at = diff_lines(PATCH)
    assert sorted(n for s, n in at if s == "RIGHT") == [1, 2, 3, 4, 5, 21, 22, 23]  # added and unchanged, by the new file's numbers
    assert sorted(n for s, n in at if s == "LEFT") == [1, 2, 3, 4, 20, 21]  # removed and unchanged, by the old's
    assert (at[("LEFT", 2)], at[("RIGHT", 2)], at[("RIGHT", 22)], at[("LEFT", 21)]) == (0, 0, 1, 1)
    assert ("LEFT", 3) in at and ("RIGHT", 4) in at  # an unchanged line is on both sides
    assert diff_lines("") == {} and diff_lines("+no hunk header") == {}
    assert ("RIGHT", 1) in diff_lines("@@ -0,0 +1 @@\n+a b\n") and len(diff_lines("@@ -0,0 +1 @@\n+a b\n")) == 1  # \n only


# --- a review: held, then one request ---------------------------------------------------------------------------------------


def test_a_comment_review_is_held_where_comments_are_allowed_always_and_on_post_is_one_request_with_its_event_commit_and_line_comments(
        owner, account, hub, direct, conn):
    asked = len(hub.requests)
    r = review(direct, account["site"], comments=(RIGHT, LEFT, RANGE))
    assert r.status_code == 202 and r.json()["reason"] == UNALLOWED, r.text
    assert reads(hub, asked) == ["/user", "/repositories/102", "/repositories/102/pulls/7", "/repositories/102/pulls/7/files"]
    assert writes(hub) == []
    asked = len(hub.requests)
    d = held_one(owner)
    assert len(hub.requests) == asked  # Approvals asks GitHub nothing
    assert (d["to"], d["body"], d["github"]) == (["octo-owner/site#7"], "Two notes, inline.", {
        "kind": "review", "template": "POST /pulls/{number}/reviews", "words": REVIEW, "repo": "octo-owner/site", "number": 7, "title": None,
        "labels": None, "event": "COMMENT", "commit_id": SHA, "base": "main", "comments": [RIGHT, LEFT, RANGE | {"start_side": "RIGHT"}],
        "method": None, "path": None, "json": None, "content_text": None, "url": "https://github.com/octo-owner/site/pull/7", "code": None, "covers": None, "allowed_always": False, "may_have_posted": False})
    row = conn.execute("SELECT action_json, content_hash FROM outbox").fetchone()
    assert row["content_hash"] == github_act.content_hash(json.loads(row["action_json"]), "Two notes, inline.")  # base or not: the same
    assert [(e["action"], e["kind"]) for e in logged(conn)] == [("held", "POST /pulls/{number}/reviews")]
    assert post(owner, d["id"]).json()["status"] == "sent"
    [sent] = writes(hub)
    assert (sent.method, sent.url.raw_path, json.loads(sent.content)) == ("POST", b"/repositories/102/pulls/7/reviews", {
        "commit_id": SHA, "event": "COMMENT", "body": "Two notes, inline.", "comments": [RIGHT, LEFT, RANGE | {"start_side": "RIGHT"}]})
    approved = logged(conn)[-1]
    assert (approved["action"], approved["kind"], approved["result"]) == ("approved", "POST /pulls/{number}/reviews",
                                                                          "https://github.com/octo-owner/site/pull/7#pullrequestreview-7001")


def test_an_approve_without_a_text_sends_none_and_a_review_without_line_comments_asks_for_no_files(owner, account, hub, direct):
    asked = len(hub.requests)
    assert review(direct, account["site"], "APPROVE", body="", comments=()).status_code == 202
    assert reads(hub, asked) == ["/user", "/repositories/102", "/repositories/102/pulls/7"]
    assert post(owner, held_one(owner)["id"], owner.code()).json()["status"] == "sent"
    assert json.loads(writes(hub)[0].content) == {"commit_id": SHA, "event": "APPROVE"}


@pytest.mark.parametrize("event", ["APPROVE", "REQUEST_CHANGES"])
def test_an_approve_and_a_request_for_changes_are_held_where_comments_are_allowed_always(owner, account, hub, direct, event):
    r = review(direct, account["site"], event, comments=())
    words = "approve a pull request" if event == "APPROVE" else REVIEW
    assert r.status_code == 202 and r.json()["reason"] == f"poster isn't allowed always to {words} on octo-owner/site"
    assert writes(hub) == []


@pytest.mark.parametrize("body", [
    {"commit_id": SHA, "body": "No event."},
    {"commit_id": SHA, "event": "PENDING", "body": "A draft on GitHub, out of loam's sight."},
    {"commit_id": SHA, "event": "approve", "body": "x"},
    {"event": "COMMENT", "body": "No commit."},
    {"commit_id": SHA.upper(), "event": "COMMENT", "body": "x"},
    {"commit_id": SHA[:39], "event": "COMMENT", "body": "x"},
    {"commit_id": "main", "event": "COMMENT", "body": "x"},
    {"commit_id": SHA, "event": "COMMENT"},  # a Comment needs its text, as GitHub does
    {"commit_id": SHA, "event": "REQUEST_CHANGES", "body": ""},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT] * 101},
    {"commit_id": SHA, "event": "COMMENT", "body": "x" * 65_000, "comments": [RIGHT | {"body": "y" * 537}]},  # their texts together
    {"commit_id": SHA, "event": "COMMENT", "body": "x" * 65_537},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"body": ""}]},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"side": "BOTH"}]},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [{k: v for k, v in RIGHT.items() if k != "side"}]},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"line": 0}]},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"position": 4}]},  # by line and side, never the diff's position
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RANGE | {"start_side": "LEFT"}]},  # a range is on one side
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"start_side": "RIGHT"}]},  # start_side without start_line
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RANGE | {"start_line": 3}]},  # its start before its line
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "comments": [RIGHT | {"path": ""}]},
    {"commit_id": SHA, "event": "COMMENT", "body": "x", "labels": ["bug"]},
])
def test_a_review_past_its_limits_or_with_more_is_422_and_asks_github_nothing(account, hub, poster, body):
    asked = len(hub.requests)
    assert poster.post(f"{API}/github/repos/{account['site']}/pulls/7/reviews", json=body).status_code == 422
    assert len(hub.requests) == asked


def test_100_line_comments_of_65536_characters_together_are_taken(account, hub, poster):
    many = [RIGHT | {"body": "y" * 655}] * 100
    assert review(poster, account["site"], body="x" * 36, comments=many).status_code == 202


# --- the head and the base: when it's asked, and on Post ---------------------------------------------------------------------


def test_a_head_moved_before_its_asked_is_409_changed_and_nothing_is_held_or_sent(owner, account, hub, poster, conn):
    hub.push(102, 7, "d" * 40)
    asked = len(hub.requests)
    r = review(poster, account["site"], "APPROVE", comments=(RIGHT,))
    assert error(r) == (409, "changed") and r.json()["error"]["message"] == (
        "octo-owner/site#7 has new commits since the agent reviewed ccccccc: read it again (get_github_pull_request) and review its head")
    assert reads(hub, asked) == ["/user", "/repositories/102", "/repositories/102/pulls/7"]  # its lines aren't asked then
    assert owner.get(OUTBOX).json()["drafts"] == [] and writes(hub) == []
    assert [(e["action"], e["kind"], e["reason"].split(":")[0]) for e in logged(conn)] == [("refused", APPROVE_KIND, "changed")]
    assert review(poster, account["site"], "APPROVE", commit_id="d" * 40).status_code == 202  # of the head now: held


@pytest.mark.parametrize("moved, said", [
    ("head", "octo-owner/site#7 has new commits since the agent reviewed ccccccc: Refuse it and ask for a new review"),
    ("base", "octo-owner/site#7 is against 'release' now, not 'main' as when the agent reviewed ccccccc: Refuse it and ask for a new review"),
])
@pytest.mark.parametrize("event", ["COMMENT", "APPROVE"])
def test_a_head_or_base_moved_between_the_ask_and_post_is_409_stale_stays_held_and_sends_nothing(owner, account, hub, poster, conn, moved,
                                                                                                said, event):
    assert review(poster, account["site"], event).status_code == 202
    if moved == "head":
        hub.push(102, 7, "d" * 40)
    else:
        hub.pulls[(102, 7)]["base"]["ref"] = "release"
    refused = post(owner, held_one(owner)["id"], owner.code() if event == "APPROVE" else None)
    assert error(refused) == (409, "stale") and refused.json()["error"]["message"] == said
    assert held_one(owner)["status"] == "held" and writes(hub) == [] and hub.submitted == []
    assert conn.execute("SELECT count(*) FROM gateway_log WHERE action = 'approved'").fetchone()[0] == 0
    if moved == "head":
        hub.push(102, 7, SHA)  # pushed back: it's of the head again
    else:
        hub.pulls[(102, 7)]["base"]["ref"] = "main"
    assert post(owner, held_one(owner)["id"], owner.code() if event == "APPROVE" else None).json()["status"] == "sent"
    assert [s["commit_id"] for s in hub.submitted] == [SHA]


@pytest.mark.parametrize("closed, said", [({"state": "closed"}, "octo-owner/site#7 is closed"),
                                          ({"state": "closed", "merged": True}, "octo-owner/site#7 is merged"),
                                          ({"state": None}, "octo-owner/site#7 is closed")])  # anything but open: closed
def test_a_closed_or_merged_pull_request_is_refused_when_asked_and_on_post_and_nothing_is_sent(owner, account, hub, poster, closed, said):
    """Its head doesn't change as it's closed or merged: without this, a review held while it was open would post."""
    assert review(poster, account["site"], "APPROVE", comments=()).status_code == 202  # held while it's open
    hub.pulls[(102, 7)].update(closed)
    asked = len(hub.requests)
    r = review(poster, account["site"], body="Other words, same head.")
    assert error(r) == (409, "changed") and r.json()["error"]["message"] == f"{said}: read it again (get_github_pull_request) and review its head"
    assert "/repositories/102/pulls/7/files" not in reads(hub, asked)
    refused = post(owner, held_one(owner)["id"], owner.code())
    assert error(refused) == (409, "stale") and refused.json()["error"]["message"] == f"{said}: Refuse it and ask for a new review"
    assert held_one(owner)["status"] == "held" and writes(hub) == [] and hub.submitted == []


def test_a_held_review_without_its_base_is_refused_on_post(owner, account, hub, poster, conn):
    """Fail closed: a held review loam kept no base for (none should be) can't be checked against the base now."""
    assert review(poster, account["site"]).status_code == 202
    with db.write(conn):
        conn.execute("UPDATE outbox SET action_json = json_remove(action_json, '$.base')")
    refused = post(owner, held_one(owner)["id"])
    assert error(refused) == (409, "stale") and refused.json()["error"]["message"] == (
        "octo-owner/site#7 is against 'main' now, and loam kept no base from when the agent reviewed ccccccc: Refuse it and ask for a new"
        " review")
    assert writes(hub) == []


# --- line comments on the diff --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("comment, said", [
    (RIGHT | {"line": 6}, "notes.md:6"),  # past the hunk
    (LEFT | {"line": 5}, "notes.md:5 (old)"),  # the old file had a line 5, but the diff doesn't show it
    (RIGHT | {"line": 22, "side": "LEFT"}, "notes.md:22 (old)"),
    (RANGE | {"start_line": 4, "line": 22}, "notes.md:4–22"),  # across two hunks
    (RANGE | {"start_line": 5, "line": 6}, "notes.md:5–6"),  # its end isn't in the diff
    (RANGE | {"start_line": 2, "line": 21, "side": "LEFT"}, "notes.md:2–21 (old)"),  # across two hunks, on the old side
    (RIGHT | {"path": "logo.png", "line": 1}, "logo.png:1"),  # GitHub shows no patch of it
    (RIGHT | {"path": "Notes.md"}, "Notes.md:3"),  # a path is GitHub's, exactly
    (RIGHT | {"path": "other.md"}, "other.md:3"),
])
def test_a_line_comment_on_no_line_of_the_diff_is_422_and_nothing_is_held(owner, account, hub, poster, comment, said):
    r = review(poster, account["site"], comments=(RIGHT, comment))
    assert error(r) == (422, "not_in_diff") and f"diff: {said}. Comment only on lines" in r.json()["error"]["message"], r.text
    assert owner.get(OUTBOX).json()["drafts"] == [] and writes(hub) == []


def test_a_range_within_one_hunk_on_either_side_and_an_unchanged_line_on_either_side_are_taken(account, poster):
    comments = (RANGE | {"start_line": 1, "line": 3, "side": "LEFT"}, RANGE | {"start_line": 21, "line": 23}, RIGHT | {"line": 4},
                LEFT | {"line": 3}, LEFT | {"line": 20})
    assert review(poster, account["site"], comments=comments).status_code == 202


def test_files_are_read_page_by_page_until_each_named_one_is_found(owner, account, hub, poster):
    hub.lists[(102, 7, "files")] = [{"filename": f"f{i}.md", "patch": "@@ -0,0 +1 @@\n+x"} for i in range(250)]
    asked = len(hub.requests)
    assert review(poster, account["site"], comments=(RIGHT | {"path": "f120.md", "line": 1},)).status_code == 202
    assert [p for p in reads(hub, asked) if "files" in p] == ["/repositories/102/pulls/7/files"] * 2  # pages 1 and 2, not 3
    assert [r.url.params["page"] for r in hub.requests[asked:] if "files" in r.url.path] == ["1", "2"]
    assert error(review(poster, account["site"], comments=(RIGHT | {"path": "f999.md", "line": 1},))) == (422, "not_in_diff")  # every page, then none


# --- an Approve: its own kind, and its code (the owner, 2026-11-27, kept by an earlier issue) ---------------------------------------


@pytest.mark.parametrize("event", ["COMMENT", "REQUEST_CHANGES"])
def test_allow_once_posts_a_comment_or_a_request_for_changes_with_the_session_alone(owner, account, hub, poster, event):
    assert review(poster, account["site"], event, comments=()).status_code == 202
    assert held_one(owner)["github"]["code"] is None
    assert post(owner, held_one(owner)["id"]).json()["status"] == "sent"


def test_allowing_an_approve_once_needs_a_fresh_code_and_without_one_or_with_a_wrong_one_sends_nothing(owner, account, hub, poster, conn):
    assert review(poster, account["site"], "APPROVE", comments=()).status_code == 202
    d = held_one(owner)
    assert (d["github"]["template"], d["github"]["words"], d["github"]["code"]) == (APPROVE_KIND, "approve a pull request", github_act.CODE_KINDS[APPROVE_KIND])
    asked = len(hub.requests)
    missing = post(owner, d["id"])
    assert error(missing) == (400, "code_required") and missing.json()["error"]["message"] == github_act.CODE_KINDS[APPROVE_KIND]
    assert error(post(owner, d["id"], "000000")) == (400, "invalid_code")
    assert len(hub.requests) == asked and held_one(owner)["status"] == "held"  # GitHub asked nothing: refused before
    before = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    assert post(owner, d["id"], owner.code()).json()["status"] == "sent"
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] > before  # its step claimed
    assert [json.loads(w.content)["event"] for w in writes(hub)] == ["APPROVE"]
    assert conn.execute("SELECT count(*) FROM github_allowance").fetchone()[0] == 0  # once is once


def test_an_approval_and_a_review_are_two_kinds_and_one_allowance_never_covers_the_other(owner, account, hub, poster, conn):
    assert review(poster, account["site"], "COMMENT", comments=()).status_code == 202
    assert post(owner, held_one(owner)["id"], owner.code(), always=True).json()["status"] == "sent"
    assert review(poster, account["site"], "REQUEST_CHANGES", body="Please fix.", comments=()).json()["status"] == "posted"  # its kind
    held = review(poster, account["site"], "APPROVE", comments=())
    assert held.json()["reason"] == "poster isn't allowed always to approve a pull request on octo-owner/site"  # not covered
    assert post(owner, held.json()["id"], owner.code(), always=True).json()["status"] == "sent"  # allowed always: a code, as ever
    assert [r[0] for r in conn.execute("SELECT kind FROM github_allowance ORDER BY id")] == ["POST /pulls/{number}/reviews", APPROVE_KIND]
    assert review(poster, account["site"], "APPROVE", body="Again.", comments=()).json()["status"] == "posted"
    with conn:  # the review allowance removed: approvals still go, comments wait again
        conn.execute("DELETE FROM github_allowance WHERE kind = 'POST /pulls/{number}/reviews'")
    assert review(poster, account["site"], "COMMENT", body="Once more.", comments=()).json()["status"] == "held"
    assert [json.loads(w.content)["event"] for w in writes(hub)] == ["COMMENT", "REQUEST_CHANGES", "APPROVE", "APPROVE"]


def test_allow_always_refused_on_post_claims_no_step_of_its_code_and_allows_nothing(owner, account, hub, poster, conn):
    assert review(poster, account["site"], "APPROVE", comments=()).status_code == 202
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"state": "paused"}).status_code == 200
    before = conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0]
    assert error(post(owner, held_one(owner)["id"], owner.code(), always=True)) == (409, "agent_paused")  # refused first: the code isn't asked
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] == before
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"state": "enabled"}).status_code == 200
    hub.push(102, 7, "d" * 40)
    code = owner.code()
    assert error(post(owner, held_one(owner)["id"], code, always=True)) == (409, "stale")
    assert conn.execute("SELECT totp_last_counter FROM owner").fetchone()[0] == before  # refused in the write: its step not claimed
    assert conn.execute("SELECT count(*) FROM github_allowance").fetchone()[0] == 0  # nor any allowance made
    hub.push(102, 7, SHA)
    assert post(owner, held_one(owner)["id"], code, always=True).json()["status"] == "sent"
    assert [tuple(r) for r in conn.execute("SELECT agent_id, source_id, kind FROM github_allowance")] == [
        (poster.id, account["site"], APPROVE_KIND)]


# --- the isolation rule, the limits, duplicates, failures, the token ---------------------------------------------------------


def test_a_restricted_agents_review_of_a_shared_pull_request_approve_included_is_held_and_posted_on_post(app, owner, account, hub, reviewer,
                                                                                                         orchestrator, conn):
    run = run_as(app, owner, orchestrator, reviewer)
    read_first(run, account["infra"], 5, "pulls")  # restricted
    asked = len(hub.requests)
    assert error(review(reviewer, account["site"])) == (403, "level")  # outside a run too: at its own level, restricted
    assert error(review(run, account["site"], "APPROVE")) == (403, "level")  # its content would go public
    assert len(hub.requests) == asked  # refused before GitHub is asked anything
    for event in ("COMMENT", "APPROVE"):
        r = review(run, account["infra"], event, body=f"{event}: as read.", number=5, commit_id=INFRA, comments=(LEFT, RANGE))
        assert r.status_code == 202, r.text
    assert [r[0] for r in conn.execute("SELECT level FROM outbox")] == [1] * 2  # the run's
    commented, approved = owner.get(OUTBOX).json()["drafts"]
    assert post(owner, commented["id"]).json()["status"] == "sent"
    assert post(owner, approved["id"], owner.code()).json()["status"] == "sent"
    assert [(w.url.raw_path, json.loads(w.content)["event"]) for w in writes(hub)] == [(b"/repositories/104/pulls/5/reviews", "COMMENT"),
                                                                                       (b"/repositories/104/pulls/5/reviews", "APPROVE")]
    assert [e["reason"] for e in logged(conn) if e["action"] == "approved"] == ["allowed once"] * 2


def test_a_held_review_is_refused_on_post_once_its_agent_reads_something_private(app, owner, account, hub, reviewer, orchestrator, conn):
    run = run_as(app, owner, orchestrator, reviewer)
    assert review(run, account["infra"], "APPROVE", number=5, commit_id=INFRA, comments=()).status_code == 202
    with db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Notes', 'read', 'x', 'x')").lastrowid
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json={"vault_grants": [{"vault_id": vault, "level": "read"}]}).status_code == 200
    asked = len(hub.requests)
    assert error(post(owner, held_one(owner)["id"], owner.code())) == (409, "level")
    assert len(hub.requests) == asked and writes(hub) == []  # refused on what loam knows: no code asked, nothing sent


def test_the_same_review_twice_is_a_duplicate_before_github_is_asked_and_reviews_count_toward_the_limits(owner, account, hub, poster):
    assert review(poster, account["site"]).status_code == 202
    asked = len(hub.requests)
    assert error(review(poster, account["site"])) == (409, "duplicate")  # its base isn't in the hash: known before GitHub's answer
    assert len(hub.requests) == asked
    assert review(poster, account["site"], comments=(LEFT,)).status_code == 202  # other line comments: another review
    assert owner.patch(f"{AGENTS}/{poster.id}", json={"max_sends_per_hour": 3}).status_code == 200
    assert review(poster, account["site"], "REQUEST_CHANGES").status_code == 202
    assert error(review(poster, account["site"], "APPROVE")) == (429, "rate_limited")
    assert writes(hub) == []


def test_only_the_accounts_own_refusals_and_actions_of_the_last_hour_count(owner, account, hub, poster, conn):
    with conn:  # 30 refusals on GitHub's answer on another account now, and 30 sent on this one two hours ago
        conn.executemany("INSERT INTO gateway_log (at, agent_id, account_id, channel, action, recipients_json, content_hash, by_id, kind,"
                         " asked_github) VALUES (strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?), 999, ?, 'github', ?, '[]', ?, 999, 'comment', ?)",
                         [(when, other, action, f"h{i}", asked) for i in range(ACCOUNT_PER_HOUR)
                          for when, other, action, asked in (("+0 seconds", account["id"] + 1, "refused", 1), ("-2 hours", account["id"], "sent", 0))])
    assert review(poster, account["site"]).status_code == 202


@pytest.mark.parametrize("code", ["no_such_label", "changed", "not_in_diff", "gone", "level"])
def test_refusals_on_githubs_answer_count_toward_the_accounts_hour_and_past_it_github_is_asked_nothing(owner, account, hub, poster, conn, code,
                                                                                                    request):
    """Each asked GitHub (a review up to 33 GETs), so a loop on one stops at the account's 30 an hour, as failed
    writes do. Never the agent's own limit (10 by default): every one of the 30 is its refusal, not a 429."""
    if code == "gone":  # GitHub answers 404 for it now: deleted, or the token lost it
        hub.repos["octo-owner"] = [r for r in hub.repos["octo-owner"] if r["id"] != 102]
    if code == "level":  # a shared repository made public on GitHub since loam's last sync: a restricted agent's words can't go there
        reviewer = request.getfixturevalue("reviewer")
        hub.find(104)["private"], hub.find(104)["visibility"] = False, "public"
    ask = {"no_such_label": lambda: add(poster, account["site"], "wontfix"),
           "changed": lambda: review(poster, account["site"], commit_id="d" * 40),  # the head is SHA
           "not_in_diff": lambda: review(poster, account["site"], comments=(RIGHT | {"line": 6},)),
           "level": lambda: review(reviewer, account["infra"], number=5, commit_id=INFRA, comments=())}.get(code, lambda: review(poster, account["site"]))
    for _ in range(ACCOUNT_PER_HOUR):
        assert error(ask())[1] == code
    asked = len(hub.requests)
    capped = ask()
    assert error(capped) == (429, "rate_limited") and f"Agents' GitHub actions on Personal on GitHub reached {ACCOUNT_PER_HOUR} in the last hour" in capped.text
    assert len(hub.requests) == asked and writes(hub) == []  # refused on what loam knows: GitHub isn't asked
    assert error(ask()) == (429, "rate_limited") and len(hub.requests) == asked  # and a 429 costs nothing, so it counts nothing
    assert [(e["action"], e["reason"].split(":")[0], e["asked_github"]) for e in logged(conn)] == (
        [("refused", code, 1)] * ACCOUNT_PER_HOUR + [("refused", "rate_limited", 0)] * 2)
    audit = owner.get(f"{UI}/gateway/log", params={"limit": 100}).json()["log"]  # the audit shows each one, newest first, and which counted
    assert [(e["action"], e["reason"].split(":")[0], e["asked_github"]) for e in audit] == (
        [("refused", "rate_limited", False)] * 2 + [("refused", code, True)] * ACCOUNT_PER_HOUR)


def test_a_refusal_decided_before_github_is_asked_never_counts(owner, account, hub, poster, conn):
    assert review(poster, account["site"]).status_code == 202  # held: 1 of the account's 30
    asked = len(hub.requests)
    for _ in range(ACCOUNT_PER_HOUR):
        assert error(review(poster, account["site"])) == (409, "duplicate")
    assert len(hub.requests) == asked and {e["asked_github"] for e in logged(conn)} == {0}
    assert review(poster, account["site"], comments=(LEFT,)).status_code == 202  # 2 of 30, not 32


def test_a_review_of_no_pull_request_is_404_and_a_refused_one_is_failed_on_post_with_its_permission(owner, account, hub, poster, conn):
    r = review(poster, account["site"], number=8)  # an issue, not a pull request
    assert error(r) == (404, "not_found") and "GitHub has no pull request #8 in octo-owner/site" in r.text
    assert logged(conn)[-1]["action"] == "failed" and owner.get(OUTBOX).json()["drafts"] == []
    assert review(poster, account["site"]).status_code == 202
    hub.permissions = "pull_requests=write"
    failed = post(owner, held_one(owner)["id"])
    assert error(failed) == (403, "github_permission") and "It needs Pull requests: Read and write" in failed.text
    assert held_one(owner)["error"].startswith("GitHub refused (HTTP 403): octo-owner's token may not do this on octo-owner/site")


def test_the_mcp_tool_reviews_with_line_comments_and_takes_a_start_side_that_is_its_side(account, hub, poster):
    failed, said = poster.tool("review_github_pull_request", repo_id=account["site"], number=7, commit_id=SHA, event="COMMENT",
                               body="Inline.", comments=[RIGHT, RANGE | {"start_side": "RIGHT"}])
    assert not failed and said["status"] == "held", said
    failed, said = poster.tool("review_github_pull_request", repo_id=account["site"], number=7, commit_id=SHA, event="COMMENT",
                               body="Inline.", comments=[RIGHT | {"line": 9}])
    assert failed and said["error"]["code"] == "not_in_diff"


def test_the_allowlist_is_exactly_the_reads_and_any_write_under_a_repository():
    """The whole set, pinned. Writes follow the token under /repositories/{id}, on the reads' guard; a label's
    removal keeps 4d's rule (an escaped `/` in its one segment)."""
    _repo, _label = "/repositories/[0-9]{1,20}", "(?:[A-Za-z0-9._~-]|%(?!2E)[0-9A-F]{2}){1,200}"
    under = f"{_repo}(?:/(?!\\.{{1,2}}(?:/|$))(?:[A-Za-z0-9._~-]|%(?!2E|2F|5C)[0-9A-F]{{2}})+)*"
    assert {m: [p.pattern for p in ps] for m, ps in github.ALLOWED.items()} == {
        "GET": ["/user", "/user/repos", "/search/issues", under, f"{_repo}/labels/{_label}"],
        "POST": [under], "PATCH": [under], "PUT": [under], "DELETE": [under, f"{_repo}/issues/[0-9]{{1,10}}/labels/{_label}"]}
    for method, path in (("POST", "/repositories/104/pulls/5/reviews"), ("POST", "/repositories/104/pulls/5/reviews/1/events"),
                         ("PUT", "/repositories/104/pulls/5/merge"), ("DELETE", "/repositories/104/pulls/5/reviews/1")):
        github.allowed(method, path)
    for method, path in (("POST", "/repositories/104/pulls/5/reviews/"), ("POST", "/repositories/104/pulls/5/./reviews"),
                         ("POST", "/repositories/104/pulls/05/reviews/../reviews"), ("POST", "/repos/octo-owner/site/pulls/5/reviews")):
        with pytest.raises(github.Unlisted):
            github.allowed(method, path)


def test_the_token_is_in_no_answer_no_log_and_no_held_row(owner, account, hub, direct, conn):
    answers = [review(direct, account["site"]).text, review(direct, account["site"], "APPROVE", comments=()).text,
               review(direct, account["site"], comments=(RIGHT | {"line": 99},)).text]
    hub.push(102, 7, "d" * 40)
    answers += [post(owner, d["id"], owner.code()).text for d in owner.get(OUTBOX).json()["drafts"]]  # stale
    hub.push(102, 7, SHA)
    hub.write_fails = "timeout"
    answers += [post(owner, d["id"], owner.code()).text for d in owner.get(OUTBOX).json()["drafts"]]  # unknown
    answers += [owner.get(OUTBOX).text, owner.get(f"{UI}/gateway/log").text]
    dumped = json.dumps([dict(r) for t in ("outbox", "gateway_log") for r in conn.execute(f"SELECT * FROM {t}")])
    assert all(OWNER_TOKEN not in a for a in answers) and OWNER_TOKEN not in dumped
    assert {e["kind"] for e in logged(conn)} == {"POST /pulls/{number}/reviews", APPROVE_KIND}
