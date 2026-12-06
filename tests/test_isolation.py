"""The isolation rule (ADR 0063 part 4b) is subsumed by levels and removed (ADR 0066 section 7). An agent whose grants
reach a repository others read (`restricted`) is at `restricted`, as every source it reads puts it, and writes where
that level goes: that repository, any other `restricted` or `private` destination, goal content while your goals are
`restricted`. Reading other restricted material in the same run no longer stops it; reading anything `private` does.
It gets your profile when it's cleared for its read level. Against tests/fake_github_api.py, never the real GitHub.
The helpers here are the GitHub tests' too."""

import httpx
import pytest

from conftest import cleared
from test_attachments import upload
from test_caldav import cal, remote  # noqa: F401  (fixtures)
from test_event_mentions import new_event
from test_github_read import AGENTS, API, INT, account, conn, hub, read  # noqa: F401  (fixtures)
from test_mcp import bearer, goal, orchestrator, run_as, setup  # noqa: F401  (fixtures)
from loam import agents, user_md
from loam.integrations import github

SECRET = "The Acme merger closes on Friday"


def act(account: dict, *repos: str) -> list[dict]:
    return [{"account_id": account["id"], "level": "act", "repos": [account[r] for r in repos] or None}]


def new(app, owner, name: str, scopes: list[str], github: list[dict] | None = None, clearance: str | None = None):
    """An agent with a token; at `clearance`, with the code that takes, when given (ADR 0066), else a new one's."""
    cleared = {"clearance": clearance, "code": owner.code()} if clearance else {}
    made = owner.post(AGENTS, json={"name": name, "scopes": scopes, "github_grants": github or []} | cleared)
    assert made.status_code == 201, made.text
    a = bearer(app, owner.post(f"{AGENTS}/{made.json()['id']}/tokens").json()["token"])
    a.id = made.json()["id"]
    return a


@pytest.fixture
def reviewer(app, owner, account):
    """Acts on example-org/infra (shared) and octo-owner/site (public): at `restricted`, infra's level."""
    return new(app, owner, "reviewer", ["assigned", "write"], act(account, "infra", "site"))


@pytest.fixture
def persona(app, owner):
    """Reads all goals: restricted."""
    return new(app, owner, "persona", ["read", "write"])


def ended(orchestrator, run, **result) -> None:
    assert orchestrator.post(f"{API}/runs/{run.run_id}/end", json={"status": "ok", **result}).status_code == 200


def level(conn, run) -> tuple[int, str | None]:
    return tuple(conn.execute("SELECT level, level_why FROM agent_run WHERE id = ?", (run.run_id,)).fetchone())


# --- what isolation was is a level now -------------------------------------------------------------------------------


def test_an_agent_on_a_shared_repository_is_restricted_and_its_run_once_it_reads_it(app, owner, account, reviewer, orchestrator, conn):
    assert agents.level_of(conn, reviewer.id) == (1, "example-org/infra, a restricted repository")  # its own token
    run = run_as(app, owner, orchestrator, reviewer)
    assert level(conn, run) == (0, None)  # its run: what it read (ADR 0066 section 4)
    assert run.get(f"{API}/github/repos/{account['infra']}/pulls/5").status_code == 200
    assert level(conn, run) == (1, "example-org/infra, a restricted repository")


def test_cleared_for_your_profile_it_gets_usermd_now_which_isolation_never_gave(app, owner, account, reviewer, orchestrator, conn):
    """ADR 0066 section 7: an agent cleared for `restricted` gets your profile (its read level is `restricted`), so what
    USER.md says may go into the repository it works in; before, an isolated agent never got it."""
    assert owner.put("/ui/api/user-md", json={"body": "The owner swims at the lido on Fridays.", "etag": user_md.etag("")}).status_code == 200
    run = run_as(app, owner, orchestrator, reviewer)
    assert conn.execute("SELECT user_md_id FROM agent_run WHERE id = ?", (run.run_id,)).fetchone()[0] is not None
    assert "lido" in run.get(f"{API}/runs/{run.run_id}/bundle").text
    assert run.post(f"{API}/user-md", json={"operations": [{"action": "add", "text": "The owner likes tea."}],
                                            "etag": user_md.etag("The owner swims at the lido on Fridays.")}).status_code == 200


def test_isolation_left_nothing_behind(app, owner, account, reviewer, conn):
    for table in ("agent_run", "outbox"):
        assert "isolated_on" not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}, table
    assert not any(hasattr(agents, f) for f in ("isolation", "isolated", "unlatch", "placed", "check_isolated", "others_wrote"))
    assert "others_wrote" not in owner.get(f"{AGENTS}/{reviewer.id}").json()


# --- goal content: by the run's level, as every destination ------------------------------------------------------------


GOAL_WRITES = {"notes": lambda c, g: c.patch(f"{API}/goals/{g['id']}", json={"notes_md": SECRET}),
               "a top-level goal": lambda c, g: c.post(f"{API}/goals", json={"title": SECRET, "horizon": "day", "date": "2026-10-20"}),
               "a subgoal": lambda c, g: c.post(f"{API}/goals", json={"title": SECRET, "parent_id": g["id"]}),
               "tags": lambda c, g: c.patch(f"{API}/goals/{g['id']}", json={"tags": ["merger"]}),
               "a file": lambda c, g: upload(c, g["id"], path=API),
               "plan again": lambda c, g: c.post(f"{API}/goals/{g['id']}/plan-again", json={"horizon": "day", "date": "2026-10-21"}),
               "an event": lambda c, g: c.post(f"{API}/events", json={"source_id": g["calendar"], "title": SECRET, "start": "2026-10-21T15:00:00+02:00"}),
               "an event's change": lambda c, g: c.patch(f"{API}/events/{g['event']}", json={"description": SECRET})}


@pytest.fixture
def calendar(app, owner, hub, remote, cal, reviewer) -> dict:
    """A calendar loam writes to, beside GitHub, and the reviewer with `calendar` (which reads nothing of yours): what
    GOAL_WRITES' events need, an event loam made among them. The calendar starts `restricted`, as every new source."""
    app.state.integrations.transport = httpx.MockTransport(
        lambda r: (hub.transport if r.url.host == github.HOST else remote.transport).handle_request(r))
    assert owner.patch(f"{AGENTS}/{reviewer.id}", json=cleared(owner, {"scopes": ["assigned", "write", "calendar"]}, reviewer.id)).status_code == 200
    return {"calendar": cal["source"]["id"], "event": new_event(owner, cal["source"]["id"])["id"]}


def test_a_restricted_run_that_read_another_agents_comment_still_writes_goal_content(app, owner, account, reviewer, persona, orchestrator,
                                                                                     conn, calendar):
    """Isolation refused it once the run read anything not placed on its repository (403 isolation): goal content carries
    no mark. At `restricted`, your goals' level, it may write it, as its own token may outside a run."""
    g = goal(owner, title="Review the platform change", assignee_id=reviewer.id) | calendar
    assert persona.post(f"{API}/goals/{g['id']}/comments", json={"body_md": SECRET}).status_code == 201
    run = run_as(app, owner, orchestrator, reviewer)
    assert SECRET in run.get(f"{API}/goals/{g['id']}/comments").text and level(conn, run)[0] == 1
    for what, write in GOAL_WRITES.items():
        r = write(run, g)
        assert r.status_code in (200, 201), (what, r.text)
    assert reviewer.patch(f"{API}/goals/{g['id']}", json={"notes_md": "Its own token too"}).status_code == 200


def test_a_private_run_writes_no_goal_content_and_no_restricted_calendar(app, owner, account, reviewer, orchestrator, conn, calendar):
    """Anything `private` read stops it: goal content and the calendar are `restricted`, so `403 level`, each naming why.
    A new goal of its own, or a subgoal, is #private instead (loam's own data, which only you read)."""
    g = goal(owner, title="Review the platform change", assignee_id=reviewer.id) | calendar
    run = run_as(app, owner, orchestrator, reviewer)
    agents.taint(conn, run.run_id, 2, "a private note")
    for what, write in GOAL_WRITES.items():
        r = write(run, g)
        if what in ("a top-level goal", "a subgoal"):
            assert r.status_code == 201 and owner.get(f"/ui/api/goals/{r.json()['id']}").json()["private"] is True, (what, r.text)
            continue
        assert r.status_code == 403 and r.json()["error"]["code"] == "level", (what, r.text)
        assert r.json()["error"]["message"].startswith("reviewer read a private note, so it writes only to private destinations, and"), what
    assert run.post(f"{API}/goals/{g['id']}/comments", json={"body_md": "Noted"}).status_code == 201  # marked: never refused for its level
