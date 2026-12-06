"""The channel gateway's core (ADR 0009) against an in-memory connector (tests/fake_channel.py), so every
real connector inherits these: accounts and their ceilings, grants and the lower of grant and ceiling, the
send policy in order (stopped or paused, grant, taint, allowlist and approval, limits), the approval queue, the audit
log, and the global stop."""

import re
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from fastapi.testclient import TestClient

from conftest import BASE, cleared
from fake_channel import SECRET, FakeChannel
from test_mcp import Agent, bearer
from loam import agents, db, gateway, secrets
from loam.app import create_app
from loam.integrations import core

UI, API = "/ui/api", "/api/v1"
ME = "owner@example.org"


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setitem(core.KINDS, "fake", FakeChannel)
    monkeypatch.setattr(FakeChannel, "sent", [])
    monkeypatch.setattr(FakeChannel, "fail", None)
    monkeypatch.setenv("FAKE_TOKEN", SECRET)
    monkeypatch.setattr(secrets, "_known", set())


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def make(app, owner):
    """make(name, *scopes) → an Agent (REST and /mcp) with a token of its own; .id is its id."""
    def new(name: str, *scopes: str) -> Agent:
        made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": name, "scopes": list(scopes or ("write",))}))
        assert made.status_code == 201, made.text
        c = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
        c.id = made.json()["id"]
        return c
    return new


def account(owner, name: str, type: str, enabled: bool = True, **policy) -> dict:
    """An account, made with the code; at `restricted` if it's yours, else `standard` (as yours and others' were private and
    normal before levels, ADR 0066), unless `policy` says its level."""
    policy = {"level": "restricted" if type == "yours" else "standard"} | policy
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "fake", "name": name, "type": type, "secret_refs": {"token": "FAKE_TOKEN"}, **policy})
    assert r.status_code == 201, r.text
    if enabled:
        r = owner.patch(f"{UI}/accounts/{r.json()['id']}", json={"enabled": True})
        assert r.status_code == 200, r.text
    return r.json()


def grant(owner, agent: Agent, *grants: dict):
    """The agent's grants, at the clearance they and its scopes need (conftest.cleared, ADR 0066): tests grant what they
    test, and a grant above a clearance has its own (tests/test_clearance.py)."""
    return owner.patch(f"{UI}/agents/{agent.id}", json=cleared(owner, {"grants": list(grants)}, agent.id))


def allow(owner, agent_id: int, *addresses: str) -> None:
    for a in addresses:
        assert owner.post(f"{UI}/recipients", json={"agent_id": agent_id, "channel": "fake", "address": a}).status_code == 201


def send(agent: Agent, account_id: int, *to: str, body: str = "The numbers are in.", **more):
    return agent.post(f"{API}/send", json={"account_id": account_id, "to": list(to), "body": body, **more})


def error(r) -> tuple[int, str]:
    return r.status_code, r.json()["error"]["code"]


def log(owner, **params) -> list[dict]:
    return owner.get(f"{UI}/gateway/log", params=params).json()["log"]


@pytest.fixture
def assistant(owner, make) -> Agent:
    """An unrestricted agent (it writes, reads nothing private) with its own account, assistant@, and a send grant on it."""
    agent = make("assistant")
    agent.account = account(owner, "assistant@", "agent", agent_id=agent.id)["id"]
    assert grant(owner, agent, {"account_id": agent.account, "level": "send"}).status_code == 200
    allow(owner, agents.OWNER_ID, ME)
    return agent


# --- the policy itself: plain code ------------------------------------------------------------------------------------


FACTS = gateway.Facts(agent="assistant", stopped=False, paused=False, enabled=True, account="assistant@", level="send", acting=0, why="", recipients=("ana@x.org",),
                      you=frozenset({ME}), allowed=frozenset({"ana@x.org"}), sent_last_hour=0, per_hour=10, size=100)


@pytest.mark.parametrize("changes, expected", [
    ({}, ("send", None)),
    ({"recipients": (ME,), "allowed": frozenset()}, ("send", None)),                        # you're always allowed
    ({"stopped": True, "paused": True, "enabled": False, "level": None, "acting": 1, "why": "all goals"},
     ("refuse", "gateway_stopped")),                                                         # the global stop before all
    ({"stopped": True, "recipients": (ME,)}, ("refuse", "gateway_stopped")),                 # even to you: nothing leaves
    ({"paused": True, "enabled": False, "level": None}, ("refuse", "agent_paused")),         # in order: paused next
    ({"enabled": False, "level": None}, ("refuse", "channel_disabled")),
    ({"level": None}, ("refuse", "no_grant")), ({"level": "read"}, ("refuse", "no_grant")),
    ({"acting": 1, "why": "all goals"}, ("refuse", "level")),                                # even to the allowlist
    ({"acting": 1, "why": "all goals", "level": "draft", "allowed": frozenset()}, ("refuse", "level")),  # approval can't lift it
    ({"acting": 2, "why": "contacts", "recipients": (ME,)}, ("send", None)),                 # to you, it may
    ({"recipients": ("eve@x.org",)}, ("hold", None)),
    ({"level": "draft"}, ("hold", None)),
    ({"sent_last_hour": 10}, ("hold", None)), ({"sent_last_hour": 9}, ("send", None)),
    ({"size": gateway.MAX_SIZE + 1}, ("hold", None)), ({"size": gateway.MAX_SIZE}, ("send", None)),
])
def test_the_policy_decides_in_order(changes, expected):
    d = gateway.decide(FACTS.__class__(**FACTS.__dict__ | changes))
    assert (d.action, d.code) == expected


def test_a_hold_gives_every_reason_and_a_refusal_names_what_it_refused():
    d = gateway.decide(FACTS.__class__(**FACTS.__dict__ | {"level": "draft", "recipients": ("eve@x.org", ME), "sent_last_hour": 10}))
    assert d.reason == ("assistant may only draft on assistant@; not on assistant's allowlist: eve@x.org;"
                        " assistant sent 10 on this channel in the last hour, its limit is 10")
    d = gateway.decide(FACTS.__class__(**FACTS.__dict__ | {"acting": 1, "why": "owner@private, a restricted account", "you": frozenset()}))
    assert d.reason == ("assistant read owner@private, a restricted account, so it can only send to you (none of your addresses"
                        " on this channel are set: Settings → Addresses); not to ana@x.org")


# --- accounts ----------------------------------------------------------------------------------------------------------


def test_an_accounts_type_sets_its_ceiling_and_a_new_one_is_restricted_whatever_its_type(owner, make):
    assistant = make("assistant")
    mine = account(owner, "owner@private", "yours", enabled=False)
    assert (mine["type"], mine["level"], mine["ceiling"], mine["agent_id"]) == ("yours", "restricted", "read", None)
    assert (mine["channel"], mine["read_only_by"], mine["secret_refs"], mine["enabled"]) == ("fake", "loam only", {"token": "FAKE_TOKEN"}, False)
    own = account(owner, "assistant@", "agent", agent_id=assistant.id, level=None)  # no level said: a new one's (ADR 0066)
    assert (own["level"], own["ceiling"], own["agent"]) == ("restricted", "send", "assistant")
    assert account(owner, "MM community", "shared", ceiling="draft")["ceiling"] == "draft"
    assert account(owner, "owner@club", "yours", level="standard")["level"] == "standard"
    for body, message in (({"type": "yours", "ceiling": "send"}, "Nothing is ever sent from your own accounts"),
                          ({"type": "agent"}, "Pick the agent"), ({"type": "agent", "agent_id": 999}, "No such agent"),
                          ({"type": "agent", "agent_id": assistant.id, "ceiling": "read"}, "its ceiling is send"),
                          ({"type": "shared", "agent_id": assistant.id}, "Only an agent's own account"), ({"type": "shared", "connector": "ics"}, "No connector")):
        r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "fake", "name": "x", "secret_refs": {"token": "FAKE_TOKEN"}} | body)
        assert r.status_code in (404, 422) and message in r.json()["error"]["message"], (body, r.text)
    # The type changes the ceiling with it; resources are what the connector discovers.
    changed = owner.patch(f"{UI}/accounts/{mine['id']}", json={"type": "shared", "ceiling": "send"}).json()
    assert (changed["type"], changed["ceiling"], changed["level"]) == ("shared", "send", "restricted")  # only a change of its own moves it
    assert owner.post(f"{UI}/integrations/{mine['id']}/discover").status_code == 200
    assert [r["name"] for r in owner.get(f"{UI}/accounts/{mine['id']}").json()["resources"]] == ["Follow-up", "Inbox"]


@pytest.mark.parametrize("ref", ["LOAM_TOTP_KEY", "loam_Token_Assistant", "INFISICAL_CLIENT_ID"])
def test_an_account_cant_name_loams_own_settings_as_its_secret(owner, monkeypatch, ref):
    monkeypatch.setenv(ref, "own-setting-value")
    r = owner.post(f"{UI}/accounts", json={"code": owner.code(), "connector": "fake", "name": "x", "type": "shared", "secret_refs": {"token": ref}})
    assert r.status_code == 422 and "loam's own setting" in r.json()["error"]["message"]
    mine = account(owner, "owner@private", "yours", enabled=False)
    r = owner.patch(f"{UI}/accounts/{mine['id']}", json={"code": owner.code(), "secret_refs": {"token": ref}})
    assert r.status_code == 422 and "loam's own setting" in r.json()["error"]["message"]
    assert owner.get(f"{UI}/accounts/{mine['id']}").json()["secret_refs"] == {"token": "FAKE_TOKEN"}


def test_a_channel_is_added_only_as_an_account_and_no_secret_value_is_ever_shown(owner, make, caplog):
    assert "fake" not in [k["kind"] for k in owner.get(f"{UI}/integrations/kinds").json()["kinds"]]
    r = owner.post(f"{UI}/integrations", json={"code": owner.code(), "kind": "fake", "name": "x", "secret_refs": {"token": "FAKE_TOKEN"}})
    assert r.status_code == 422 and "Settings → Channels" in r.json()["error"]["message"]
    core.check_kind(FakeChannel)  # a connector is a kind on the integration contract, plus Channel
    assistant = make("assistant")
    acct = account(owner, "assistant@", "agent", agent_id=assistant.id)
    assert owner.get(f"{UI}/integrations").json() == {"integrations": [], "attention": 0}  # listed under Accounts instead
    grant(owner, assistant, {"account_id": acct["id"], "level": "send"})
    allow(owner, assistant.id, "ana@x.org")
    FakeChannel.fail = "connection reset"
    r = send(assistant, acct["id"], "ana@x.org")
    assert error(r) == (502, "remote") and SECRET not in r.text and "[redacted]" in r.json()["error"]["message"]
    for path in ("accounts", f"accounts/{acct['id']}", "gateway/log", "integrations", f"integrations/{acct['id']}"):
        assert SECRET not in owner.get(f"{UI}/{path}").text, path
    assert SECRET not in caplog.text


def test_only_your_session_manages_channels_tokens_get_403(owner, assistant):
    assistant.post(f"{API}/send", json={"account_id": assistant.account, "to": ["eve@x.org"], "body": "Hi"})
    [draft] = owner.get(f"{UI}/outbox").json()["drafts"]
    for method, path, body in (("GET", "accounts", None), ("PATCH", f"accounts/{assistant.account}", {"ceiling": "send"}),
                               ("POST", "recipients", {"agent_id": assistant.id, "channel": "fake", "address": "eve@x.org"}),
                               ("PATCH", "recipients/1", {"main": True}),
                               ("GET", "outbox", None), ("POST", f"outbox/{draft['id']}/send", None), ("GET", "gateway/log", None)):
        r = assistant.request(method, f"{API}/{path}", json=body)
        assert error(r) == (403, "owner_only"), (path, r.text)
        assert assistant.request(method, f"{UI}/{path}", json=body).status_code == 401  # and a token never opens /ui/api
    assert owner.get(f"{UI}/outbox").json()["drafts"][0]["status"] == "held" and FakeChannel.sent == []


# --- grants ------------------------------------------------------------------------------------------------------------


def test_a_grant_above_the_ceiling_or_on_another_agents_account_is_refused_with_the_reason(owner, make):
    assistant, briefing = make("assistant"), make("briefing")
    mine, club = account(owner, "owner@private", "yours"), account(owner, "MM community", "shared", ceiling="draft")
    hers = account(owner, "assistant@", "agent", agent_id=assistant.id)
    for g, message in (({"account_id": mine["id"], "level": "send"}, "Send on owner@private is more than it allows: it's yours, and nothing is ever sent"),
                       ({"account_id": club["id"], "level": "send"}, "Send on MM community is more than it allows: its ceiling is draft"),
                       ({"account_id": hers["id"], "level": "read"}, "assistant@ belongs to assistant: no other agent can be granted it"),
                       ({"account_id": mine["id"], "level": "read", "resources": [123]}, "Resources on owner@private")):
        r = grant(owner, briefing, g)
        assert error(r) == (422, "invalid") and message in r.json()["error"]["message"], r.text
    owner.post(f"{UI}/integrations/{mine['id']}/discover")
    inbox = next(r["id"] for r in owner.get(f"{UI}/accounts/{mine['id']}").json()["resources"] if r["name"] == "Inbox")
    r = grant(owner, briefing, {"account_id": club["id"], "level": "draft"}, {"account_id": mine["id"], "level": "read", "resources": [inbox]})
    assert r.status_code == 200 and r.json()["grants"] == [{"account_id": mine["id"], "level": "read", "resources": [inbox]},
                                                          {"account_id": club["id"], "level": "draft", "resources": None}]
    assert [(g["agent"], g["level"], g["effective"]) for g in owner.get(f"{UI}/accounts/{club['id']}").json()["grants"]] == [("briefing", "draft", "draft")]

    # An account may not change under a grant it would then exceed: no grant is ever above a ceiling.
    r = owner.patch(f"{UI}/accounts/{club['id']}", json={"ceiling": "read"})
    assert error(r) == (409, "granted") and "briefing has a draft grant" in r.json()["error"]["message"]
    assert error(owner.patch(f"{UI}/accounts/{club['id']}", json={"type": "agent", "agent_id": assistant.id})) == (409, "granted")
    assert owner.patch(f"{UI}/accounts/{club['id']}", json={"ceiling": "send"}).status_code == 200  # raising it is fine


def test_effective_access_is_the_lower_of_grant_and_ceiling_and_nothing_on_another_agents_account():
    shared = {"type": "shared", "agent_id": None, "ceiling": "draft"}
    assert [agents.grant_level(shared, 1, level) for level in agents.LEVELS] == ["read", "draft", "draft"]
    assert agents.grant_level({"type": "yours", "agent_id": None, "ceiling": "read"}, 1, "send") == "read"
    assert agents.grant_level({"type": "agent", "agent_id": 2, "ceiling": "send"}, 1, "send") is None
    assert agents.grant_level({"type": "agent", "agent_id": 1, "ceiling": "send"}, 1, "send") == "send"


def test_grants_are_versioned_with_the_agent_and_a_deleted_accounts_grant_grants_nothing(owner, make):
    assistant = make("assistant")
    hers = account(owner, "assistant@", "agent", agent_id=assistant.id)
    club = account(owner, "MM community", "shared", ceiling="send")
    grant(owner, assistant, {"account_id": hers["id"], "level": "send"})
    grant(owner, assistant, {"account_id": hers["id"], "level": "send"})  # the same again: no new version
    grant(owner, assistant, {"account_id": hers["id"], "level": "draft"}, {"account_id": club["id"], "level": "read"})
    versions = owner.get(f"{UI}/agents/{assistant.id}/versions").json()["versions"]
    assert [len(v["grants"]) for v in versions] == [2, 1, 0]
    assert owner.post(f"{UI}/agents/{assistant.id}/versions/2/restore").json()["grants"] == [
        {"account_id": hers["id"], "level": "send", "resources": None}]
    assert assistant.get(f"{API}/me").json()["scopes"] == ["messages", "send", "write"]  # a draft or send grant is the `send` scope; any grant `messages`

    assert owner.delete(f"{UI}/accounts/{club['id']}").status_code == 204
    grant(owner, assistant, {"account_id": hers["id"], "level": "send"}, {"account_id": club["id"], "level": "read"})
    assert owner.get(f"{UI}/agents/{assistant.id}").json()["grants"] == [{"account_id": hers["id"], "level": "send", "resources": None}]


# --- sending -----------------------------------------------------------------------------------------------------------


def test_an_allowed_recipient_gets_the_message_and_the_audit_keeps_a_hash_not_the_text(owner, assistant):
    allow(owner, assistant.id, "Ana@X.org")
    r = send(assistant, assistant.account, " ana@x.org ", ME, subject="Q3", body="The numbers are in.", in_reply_to="<m1@x.org>")
    assert r.status_code == 200 and r.json() == {"status": "sent", "remote_key": "fake-1"}, r.text
    assert FakeChannel.sent == [core.Message(("ana@x.org", ME), "The numbers are in.", "Q3", "<m1@x.org>")]
    [entry] = log(owner)
    assert (entry["action"], entry["agent"], entry["by"], entry["to"], entry["channel"]) == ("sent", "assistant", "assistant", ["ana@x.org", ME], "fake")
    assert entry["content_hash"] == gateway.content_hash(FakeChannel.sent[0]) and "numbers" not in str(entry)


def test_anyone_else_waits_for_your_approval_and_goes_out_exactly_as_shown(owner, assistant):
    r = send(assistant, assistant.account, "eve@x.org", subject="Hello", body="Full text\nwith two lines")
    assert r.status_code == 202 and r.json()["status"] == "held" and r.json()["reason"] == "not on assistant's allowlist: eve@x.org"
    assert FakeChannel.sent == []
    queue = owner.get(f"{UI}/outbox").json()
    [draft] = queue["drafts"]
    assert queue["held"] == 1
    assert {k: draft[k] for k in ("agent", "account", "channel", "to", "subject", "body", "reason", "status")} == {
        "agent": "assistant", "account": "assistant@", "channel": "fake", "to": ["eve@x.org"], "subject": "Hello", "body": "Full text\nwith two lines",
        "reason": "not on assistant's allowlist: eve@x.org", "status": "held"}

    sent = owner.post(f"{UI}/outbox/{draft['id']}/send")
    assert sent.status_code == 200 and sent.json()["status"] == "sent", sent.text
    assert FakeChannel.sent == [core.Message(("eve@x.org",), "Full text\nwith two lines", "Hello")]
    assert error(owner.post(f"{UI}/outbox/{draft['id']}/send")) == (409, "decided")  # never twice
    assert owner.get(f"{UI}/outbox").json() == {"drafts": [], "held": 0, "stopped": False}
    assert [(e["action"], e["by"]) for e in log(owner)] == [("approved", "me"), ("held", "assistant")]

    send(assistant, assistant.account, "eve@x.org", body="Second thoughts")
    [second] = owner.get(f"{UI}/outbox").json()["drafts"]
    assert owner.post(f"{UI}/outbox/{second['id']}/discard").json()["status"] == "discarded"
    assert len(FakeChannel.sent) == 1 and log(owner)[0]["action"] == "discarded"


def test_discard_works_while_its_being_sent_and_a_send_that_finishes_after_leaves_it_discarded(owner, assistant, conn, monkeypatch):
    """ADR 0063 (4c): a crash while sending left a row no one could clear. Discard takes one that's `sending`; the send
    that was on its way logs `approved`, and the row stays discarded."""
    send(assistant, assistant.account, "eve@x.org", body="On its way")
    [draft] = owner.get(f"{UI}/outbox").json()["drafts"]
    real = FakeChannel.send

    def meanwhile(self, ctx, message):  # you press Discard while the connector sends it
        assert owner.get(f"{UI}/outbox").json()["drafts"][0]["status"] == "sending"
        assert owner.post(f"{UI}/outbox/{draft['id']}/discard").json()["status"] == "discarded"
        return real(self, ctx, message)

    monkeypatch.setattr(FakeChannel, "send", meanwhile)
    assert owner.post(f"{UI}/outbox/{draft['id']}/send").json()["status"] == "discarded"
    assert FakeChannel.sent == [core.Message(("eve@x.org",), "On its way")]  # it went: the log says so
    assert [e["action"] for e in log(owner)][:2] == ["approved", "discarded"]
    assert conn.execute("SELECT status FROM outbox WHERE id = ?", (draft["id"],)).fetchone()[0] == "discarded"
    assert error(owner.post(f"{UI}/outbox/{draft['id']}/discard")) == (409, "decided")


def test_a_draft_grant_holds_everything_and_limits_hold_what_would_otherwise_go(owner, assistant):
    allow(owner, assistant.id, "ana@x.org")
    owner.patch(f"{UI}/agents/{assistant.id}", json={"max_sends_per_hour": 2})
    assert [send(assistant, assistant.account, "ana@x.org").status_code for _ in range(3)] == [200, 200, 202]
    [held] = owner.get(f"{UI}/outbox").json()["drafts"]
    assert held["reason"] == "assistant sent 2 on this channel in the last hour, its limit is 2"
    assert send(assistant, assistant.account, ME, body="x" * (gateway.MAX_SIZE + 1)).json()["reason"].startswith("assistant sent 2")
    owner.patch(f"{UI}/agents/{assistant.id}", json={"max_sends_per_hour": 100})
    assert send(assistant, assistant.account, ME, body="x" * (gateway.MAX_SIZE + 1)).json()["reason"] == "longer than 20,000 characters"
    assert error(assistant.post(f"{API}/send", json={"account_id": assistant.account, "to": [ME], "body": "x", "attachments": ["a.pdf"]})) == (422, "invalid")

    grant(owner, assistant, {"account_id": assistant.account, "level": "draft"})
    r = send(assistant, assistant.account, "ana@x.org")
    assert r.status_code == 202 and r.json()["reason"] == "assistant may only draft on assistant@"
    assert len(FakeChannel.sent) == 2


def test_a_restricted_agent_sends_only_to_you_on_every_connector(owner, make):
    """Taint: reading all goals, contacts or a private account; refused even to its allowlist, and approval can't lift it."""
    reader, crm = make("reader", "read", "write"), make("crm", "read", "contacts")
    mail, private = account(owner, "MM community", "shared", ceiling="send"), account(owner, "owner@private", "yours")
    inbox_reader, club_reader = make("inbox-reader"), make("club-reader")
    normal = account(owner, "owner@club", "yours", level="standard")
    grant(owner, inbox_reader, {"account_id": private["id"], "level": "read"}, {"account_id": mail["id"], "level": "send"})
    grant(owner, club_reader, {"account_id": normal["id"], "level": "read"}, {"account_id": mail["id"], "level": "send"})
    for agent in (reader, crm):
        grant(owner, agent, {"account_id": mail["id"], "level": "send"})
    allow(owner, agents.OWNER_ID, ME)
    for agent, name, why in ((reader, "reader", "all goals"), (crm, "crm", "contacts"),  # the highest: contacts are private
                             (inbox_reader, "inbox-reader", "owner@private, a restricted account")):
        allow(owner, agent.id, "ana@x.org")
        r = send(agent, mail["id"], "ana@x.org")
        assert error(r) == (403, "level") and r.json()["error"]["message"].startswith(f"{name} read {why}, so it can only send to you")
        assert send(agent, mail["id"], ME).status_code == 200  # to you, it may
    allow(owner, club_reader.id, "ana@x.org")
    assert send(club_reader, mail["id"], "ana@x.org").status_code == 200  # a normal account doesn't restrict
    assert [e["action"] for e in log(owner) if e["agent"] == "reader"] == ["sent", "refused"]
    assert owner.get(f"{UI}/outbox").json()["drafts"] == []


def test_paused_switched_off_or_without_a_grant_its_refused_and_logged(owner, assistant, make):
    allow(owner, assistant.id, "ana@x.org")
    nobody = make("nobody")
    assert error(send(nobody, assistant.account, ME)) == (403, "scope")  # no draft or send grant: no `send` scope at all
    other = account(owner, "MM community", "shared", ceiling="send")
    assert error(send(assistant, other["id"], ME)) == (403, "no_grant")
    assert error(send(assistant, 999, ME)) == (404, "not_found")
    owner.patch(f"{UI}/accounts/{assistant.account}", json={"enabled": False})
    assert error(send(assistant, assistant.account, "ana@x.org")) == (403, "channel_disabled")
    owner.patch(f"{UI}/accounts/{assistant.account}", json={"enabled": True})
    owner.patch(f"{UI}/agents/{assistant.id}", json={"state": "paused"})
    assert error(send(assistant, assistant.account, "ana@x.org")) == (403, "agent_paused")
    assert [e["reason"].split(":")[0] for e in log(owner) if e["action"] == "refused"] == ["channel_disabled", "no_grant"]
    assert FakeChannel.sent == []


def test_an_approval_checks_again_what_approval_cant_lift(owner, assistant, make):
    send(assistant, assistant.account, "eve@x.org")
    [draft] = owner.get(f"{UI}/outbox").json()["drafts"]
    owner.patch(f"{UI}/agents/{assistant.id}", json={"state": "paused"})
    assert error(owner.post(f"{UI}/outbox/{draft['id']}/send")) == (409, "agent_paused")
    owner.patch(f"{UI}/agents/{assistant.id}", json=cleared(owner, {"state": "enabled", "scopes": ["read", "write"]}, assistant.id))  # it reads all goals now
    r = owner.post(f"{UI}/outbox/{draft['id']}/send")
    assert error(r) == (409, "level")
    owner.patch(f"{UI}/agents/{assistant.id}", json=cleared(owner, {"scopes": ["write"]}, assistant.id))
    FakeChannel.fail = "connection reset"
    assert error(owner.post(f"{UI}/outbox/{draft['id']}/send")) == (502, "remote")
    [again] = owner.get(f"{UI}/outbox").json()["drafts"]
    assert again["status"] == "held" and "connection reset" in again["error"]  # back in the queue, with why
    FakeChannel.fail = None
    assert owner.post(f"{UI}/outbox/{draft['id']}/send").json()["status"] == "sent" and len(FakeChannel.sent) == 1
    assert [e["action"] for e in log(owner)][:2] == ["approved", "failed"]


def test_mcp_offers_send_only_with_a_grant_and_answers_as_rest(owner, assistant, make):
    assert "send" in assistant.names() and "send" not in make("nobody").names()
    failed, answer = assistant.tool("send", account_id=assistant.account, to=["eve@x.org"], body="Hi")
    assert not failed and answer["status"] == "held"
    failed, answer = assistant.tool("send", account_id=assistant.account + 1000, to=[ME], body="Hi")
    assert failed and answer["error"]["code"] == "not_found"


def test_allowlists_and_your_addresses_are_kept_per_channel(owner, assistant):
    r = owner.post(f"{UI}/recipients", json={"agent_id": assistant.id, "channel": "fake", "address": "  Ana@X.org "})
    assert r.status_code == 201 and r.json()["address"] == "ana@x.org"
    assert owner.post(f"{UI}/recipients", json={"agent_id": assistant.id, "channel": "fake", "address": "ana@x.org"}).json()["id"] == r.json()["id"]
    for body in ({"channel": "pigeon"}, {"address": "two words"}, {"agent_id": 999}):  # no such channel
        assert owner.post(f"{UI}/recipients", json={"agent_id": assistant.id, "channel": "fake", "address": "x@y"} | body).status_code in (404, 422)
    assert [x["address"] for x in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"]] == [ME]
    assert owner.delete(f"{UI}/recipients/{r.json()['id']}").status_code == 204
    assert send(assistant, assistant.account, "ana@x.org").status_code == 202


def test_one_of_your_addresses_is_your_main_one_on_its_channel(owner, assistant, conn):
    """What loam sends you itself (the daily briefing) goes to it only; with none marked, to all yours. An allowlist
    entry is never main. Each change of which one is takes a fresh code."""
    other = owner.post(f"{UI}/recipients", json={"agent_id": 0, "channel": "fake", "address": "me2@x.org"}).json()
    yours = lambda: [(r["address"], r["main"]) for r in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"]]
    mine = next(r for r in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"] if r["address"] == ME)
    main = lambda r, on=True: owner.patch(f"{UI}/recipients/{r['id']}", json={"main": on, "code": owner.code()})
    assert other["main"] is False and gateway.to_you(conn, "fake") == sorted([ME, "me2@x.org"])
    assert main(other).json()["main"] is True
    assert main(mine).status_code == 200
    assert sorted(yours()) == sorted([(ME, True), ("me2@x.org", False)])  # the one before isn't any more
    assert gateway.to_you(conn, "fake") == [ME]
    allowed = owner.post(f"{UI}/recipients", json={"agent_id": assistant.id, "channel": "fake", "address": "ana@x.org"}).json()
    assert owner.patch(f"{UI}/recipients/{allowed['id']}", json={"main": True}).status_code == 422
    assert owner.patch(f"{UI}/recipients/{other['id'] + 1000}", json={"main": True}).status_code == 404
    assert owner.patch(f"{UI}/recipients/{mine['id']}", json={"main": True, "surprise": 1}).status_code == 422
    assert main(mine, False).json()["main"] is False
    assert gateway.to_you(conn, "fake") == sorted([ME, "me2@x.org"])
    assert main(other).status_code == 200
    assert owner.request("DELETE", f"{UI}/recipients/{other['id']}", json={"code": owner.code()}).status_code == 204  # the main one gone: all yours again
    assert gateway.to_you(conn, "fake") == [ME]


@pytest.mark.parametrize("change", ["main", "removed"])
def test_changing_or_removing_your_own_addresses_takes_a_fresh_code(owner, assistant, conn, change):
    """Your main email address is where a password reset's link goes, so making another one main, and removing
    one of yours, take a fresh 6-digit code: refused without one (not counted) and with a wrong one (counted), nothing
    written; each code once; a fresh one works, audited by name."""
    other = owner.post(f"{UI}/recipients", json={"agent_id": 0, "channel": "fake", "address": "me2@x.org"}).json()["id"]
    mine = next(r for r in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"] if r["address"] == ME)["id"]
    path = f"{UI}/recipients/{other}"
    send = (lambda code: owner.patch(path, json={"main": True} | code)) if change == "main" else \
        (lambda code: owner.request("DELETE", path, json=code or None))
    state = lambda: (conn.execute("SELECT id, address, main FROM recipient ORDER BY id").fetchall(),
                     conn.execute("SELECT count(*) FROM destination_log").fetchone()[0])
    failed = lambda: conn.execute("SELECT count(*) FROM login_attempt WHERE success = 0").fetchone()[0]
    before = state()
    r = send({})
    assert error(r) == (400, "code_required") and r.json()["error"]["message"] == gateway.YOURS_CODE
    assert failed() == 0  # nothing guessed
    code = owner.code()
    assert error(send({"code": f"{(int(code) + 1) % 1_000_000:06d}"})) == (400, "invalid_code")
    assert failed() == 1 and state() == before
    used = owner.code()
    assert owner.patch(f"{UI}/recipients/{mine}", json={"main": True, "code": used}).status_code == 200  # by another change
    assert error(send({"code": used})) == (400, "invalid_code")  # each code once
    assert send({"code": owner.code()}).status_code in (200, 204)
    assert [(r["id"], r["main"]) for r in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"]] == \
        ([(other, True), (mine, False)] if change == "main" else [(mine, True)])
    audited = [r[0] for r in conn.execute("SELECT fields FROM destination_log WHERE fields LIKE 'recipients.%' ORDER BY id")]
    assert audited == [f"recipients.{mine}.main", f"recipients.{other}.{change}"]


def test_adding_an_address_or_saying_the_same_again_takes_no_code_nor_does_an_allowlist(owner, assistant):
    """Adding one of yours only adds where loam may reach you; marking the main one main again changes nothing; an
    agent's allowlist isn't yours. Unmarking the main one is a change (the reset then has nowhere to go): a code."""
    added = owner.post(f"{UI}/recipients", json={"agent_id": 0, "channel": "fake", "address": "me2@x.org"})
    assert added.status_code == 201
    path = f"{UI}/recipients/{added.json()['id']}"
    assert owner.patch(path, json={"main": True, "code": owner.code()}).status_code == 200
    assert owner.patch(path, json={"main": True}).json()["main"] is True
    assert error(owner.patch(path, json={"main": False})) == (400, "code_required")
    allowed = owner.post(f"{UI}/recipients", json={"agent_id": assistant.id, "channel": "fake", "address": "ana@x.org"})
    assert allowed.status_code == 201 and owner.delete(f"{UI}/recipients/{allowed.json()['id']}").status_code == 204


def test_me_tells_an_agent_that_may_send_where_a_message_to_you_goes(owner, assistant, make):
    """Your main address on each channel it may send on, or with none marked all yours, or none set (your decision: Assistant
    sends you everything there, unless you ask for another). A draft grant counts; a read grant is told nothing."""
    assert assistant.tool("me")[1]["owner_addresses"] == assistant.get(f"{API}/me").json()["owner_addresses"] == {"fake": [ME]}
    other = owner.post(f"{UI}/recipients", json={"agent_id": 0, "channel": "fake", "address": "me2@x.org"}).json()
    assert assistant.get(f"{API}/me").json()["owner_addresses"] == {"fake": sorted([ME, "me2@x.org"])}
    assert owner.patch(f"{UI}/recipients/{other['id']}", json={"main": True, "code": owner.code()}).status_code == 200
    assert assistant.get(f"{API}/me").json()["owner_addresses"] == {"fake": ["me2@x.org"]}
    for r in owner.get(f"{UI}/recipients", params={"agent_id": 0}).json()["recipients"]:
        assert owner.request("DELETE", f"{UI}/recipients/{r['id']}", json={"code": owner.code()}).status_code == 204
    assert assistant.get(f"{API}/me").json()["owner_addresses"] == {"fake": []}  # none set: ask where
    club = account(owner, "MM community", "shared", ceiling="send")
    drafter, reader = make("drafter"), make("reader")
    assert grant(owner, drafter, {"account_id": club["id"], "level": "draft"}).status_code == 200
    assert grant(owner, reader, {"account_id": club["id"], "level": "read"}).status_code == 200
    assert drafter.get(f"{API}/me").json()["owner_addresses"] == {"fake": []}
    assert reader.get(f"{API}/me").json()["owner_addresses"] == {}


def test_the_audit_is_kept_a_year_and_a_decided_drafts_text_30_days(owner, assistant, conn):
    send(assistant, assistant.account, ME)
    send(assistant, assistant.account, "eve@x.org")
    [draft] = owner.get(f"{UI}/outbox").json()["drafts"]
    owner.post(f"{UI}/outbox/{draft['id']}/discard")
    send(assistant, assistant.account, "eve@x.org")
    later = datetime.now(UTC) + timedelta(days=31)
    gateway.purge(conn, later)
    assert [r["status"] for r in conn.execute("SELECT status FROM outbox")] == ["held"]  # waiting for you, still
    assert conn.execute("SELECT count(*) FROM gateway_log").fetchone()[0] == 4
    gateway.purge(conn, later + timedelta(days=365))
    assert conn.execute("SELECT count(*) FROM gateway_log").fetchone()[0] == 0


# --- the global stop: it refuses, it doesn't hold -------------------------------------------------------------


def stop(owner, on: bool = True) -> dict:
    r = owner.patch(f"{UI}/gateway/stop", json={"stopped": on})
    assert r.status_code == 200, r.text
    return r.json()


def test_stopped_every_agents_send_is_refused_on_rest_and_mcp_logged_and_nothing_is_queued(owner, assistant, make):
    other = make("briefing")
    club = account(owner, "MM community", "shared", ceiling="send")
    grant(owner, other, {"account_id": club["id"], "level": "send"})
    allow(owner, other.id, "ana@x.org")
    assert stop(owner)["stopped"] is True
    for agent, acct, to in ((assistant, assistant.account, ME), (assistant, assistant.account, "eve@x.org"), (other, club["id"], "ana@x.org")):
        r = send(agent, acct, to)  # what would be sent, and what would be held: both refused
        assert error(r) == (403, "gateway_stopped") and "stopped" in r.json()["error"]["message"], r.text
    failed, answer = assistant.tool("send", account_id=assistant.account, to=[ME], body="Hi")
    assert failed and answer["error"]["code"] == "gateway_stopped"
    assert FakeChannel.sent == [] and owner.get(f"{UI}/outbox").json() == {"drafts": [], "held": 0, "stopped": True}  # the badge says so
    assert [(e["action"], e["reason"].split(":")[0]) for e in log(owner)] == [("refused", "gateway_stopped")] * 4

    # Only outgoing messages: everything else carries on.
    assert assistant.post(f"{API}/goals", json={"title": "Report", "horizon": "day", "date": "2026-10-21"}).status_code == 201
    stop(owner, False)
    assert owner.get(f"{UI}/outbox").json()["stopped"] is False
    assert send(assistant, assistant.account, ME).status_code == 200 and len(FakeChannel.sent) == 1


def test_stopped_a_held_draft_stays_held_and_discard_still_works(owner, assistant):
    send(assistant, assistant.account, "eve@x.org", body="First")
    send(assistant, assistant.account, "eve@x.org", body="Second")
    first, second = owner.get(f"{UI}/outbox").json()["drafts"]
    stop(owner)
    assert error(owner.post(f"{UI}/outbox/{first['id']}/send")) == (409, "gateway_stopped")
    assert owner.get(f"{UI}/outbox").json()["drafts"][0] == first and FakeChannel.sent == []  # untouched, still held
    assert owner.post(f"{UI}/outbox/{second['id']}/discard").json()["status"] == "discarded"
    stop(owner, False)
    assert owner.post(f"{UI}/outbox/{first['id']}/send").json()["status"] == "sent"
    assert FakeChannel.sent == [core.Message(("eve@x.org",), "First")]


def test_only_your_session_flips_the_stop_each_flip_is_logged_and_it_survives_a_restart(owner, assistant, settings):
    assert owner.get(f"{UI}/gateway/stop").json() == {"stopped": False, "history": []}  # never on: off
    for method in ("GET", "PATCH"):
        assert error(assistant.request(method, f"{API}/gateway/stop", json={"stopped": True})) == (403, "owner_only")
        assert assistant.request(method, f"{UI}/gateway/stop", json={"stopped": True}).status_code == 401
    assert error(owner.patch(f"{UI}/gateway/stop", json={"stopped": "yes please"})) == (422, "invalid")
    assert owner.get(f"{UI}/gateway/stop").json()["stopped"] is False

    stop(owner)
    stop(owner)  # already on: no second flip
    stop(owner, False)
    on = stop(owner)
    assert [(h["stopped"], h["by"]) for h in on["history"]] == [(True, "me"), (False, "me"), (True, "me")]
    assert on["history"][0]["at"] >= on["history"][1]["at"] >= on["history"][2]["at"]

    restarted = create_app(settings)  # the switch is read back as it was
    me = TestClient(restarted, base_url=BASE, headers=dict(owner.headers), cookies=owner.cookies)
    assert me.get(f"{UI}/gateway/stop").json() == on
    assert error(send(Agent(restarted, base_url=BASE, headers=dict(assistant.headers)), assistant.account, ME)) == (403, "gateway_stopped")


def test_the_log_shows_the_latest_20_and_pages_on_before_a_row(owner, assistant):
    """20 by default, up to 500 when asked; `before` the oldest row shown goes on below it, so a row logged
    meanwhile is neither shown twice nor makes one skip."""
    owner.patch(f"{UI}/accounts/{assistant.account}", json={"enabled": False})  # each send is refused, and logged
    for i in range(25):
        send(assistant, assistant.account, f"r{i}@x.org")
    every = log(owner, limit=500)
    assert len(every) == 25 and every[0]["to"] == ["r24@x.org"]
    first = log(owner)
    assert first == every[:20]
    send(assistant, assistant.account, "late@x.org")
    assert log(owner, before=first[-1]["id"]) == every[20:]
    assert log(owner, agent_id=assistant.id, before=first[-1]["id"], limit=2) == every[20:22]
    assert log(owner, agent_id=assistant.id + 1, before=first[-1]["id"]) == []
    assert owner.get(f"{UI}/gateway/log", params={"limit": 501}).status_code == 422


def test_a_runs_sends_holds_and_refusals_are_logged_against_it_and_counted_in_its_run_log(owner, assistant, app):
    """The gateway's record of a run is loam's own, whatever the runner reports."""
    orchestrator = bearer(app, owner.post(f"{UI}/orchestrator/tokens").json()["token"])
    assert owner.post(f"{UI}/agents/{assistant.id}/run-now").status_code == 200
    run = orchestrator.post(f"{API}/agents/{assistant.id}/runs").json()
    in_run = bearer(app, run["run_token"])
    assert send(in_run, assistant.account, ME).status_code == 200
    assert send(in_run, assistant.account, "eve@x.org").status_code == 202  # held: not on the allowlist
    assert send(assistant, assistant.account, ME).status_code == 200  # its own token, outside the run
    entries = log(owner, agent_id=assistant.id)
    assert [(e["action"], e["run_id"]) for e in entries] == [("sent", None), ("held", run["run_id"]), ("sent", run["run_id"])]
    assert orchestrator.post(f"{API}/runs/{run['run_id']}/end", json={"status": "ok"}).status_code == 200
    [listed] = owner.get(f"{UI}/agents/{assistant.id}/runs").json()["runs"]
    assert listed["gateway"] == {"sent": 1, "held": 1} and listed["transcript"] is False and listed["tools"] is None


def test_an_unrestricted_agent_exports_for_your_mac_not_enforced_and_only_for_your_session(owner, make, app):
    """An agent that reads no private data (its own goals, a normal account) exports, labelled not enforced."""
    assistant = make("Assistant Bot", "assigned", "write")
    standard = owner.patch(f"{UI}/agents/{assistant.id}", json={"clearance": "standard", "code": owner.code()})  # cleared for no more (ADR 0066)
    assert standard.status_code == 200, standard.text
    normal = account(owner, "community", "shared", level="standard")
    assert grant(owner, assistant, {"account_id": normal["id"], "level": "read"}).status_code == 200  # a normal account doesn't restrict it
    owner.patch(f"{UI}/agents/{assistant.id}", json={"description": "Plans my week", "model": "claude-opus-5-5", "builtin_tools": ["read", "grep"],
                                                 "soul_md": "---\nname: x\n---\nYou are Assistant."})
    exported = owner.get(f"{UI}/agents/{assistant.id}/export")
    assert exported.status_code == 200, exported.text
    e = exported.json()
    assert (e["runtime"], e["enforced"], e["command"]) == ("claude-code", False, "LOAM_TOKEN=… claude --agent assistant-bot")
    [agent_file] = e["files"]
    assert agent_file["path"] == "~/.claude/agents/assistant-bot.md"
    head, body = agent_file["content"].split("\n---\n", 1)
    assert head.splitlines() == ['---', 'name: "assistant-bot"', 'description: "Plans my week"', "tools: Grep, Read, mcp__loam__*",
                                 'model: "claude-opus-5-5"', "mcpServers:", "  - loam:", "      type: http", '      url: "https://testserver/mcp"',
                                 "      headers:", '        Authorization: "Bearer ${LOAM_TOKEN}"']
    assert body.startswith("\nYou are Assistant.\n\n# loam API")  # the soul without its frontmatter, then the primer
    assert not re.search(r"loam(run|orch)?_[a-z0-9-]*_?[A-Za-z0-9]{32}", exported.text)  # no token in it: $LOAM_TOKEN is yours to set
    assert error(assistant.get(f"{API}/agents/{assistant.id}/export")) == (403, "owner_only")  # no token gets it



@pytest.mark.parametrize("scopes, private_grant, why", [
    (("read",), False, "Assistant's clearance is restricted,"),
    (("read", "contacts"), False, "Assistant's clearance is private,"),
    (("assigned", "write"), True, "Assistant's clearance is restricted,"),
])
def test_a_restricted_agent_is_never_exported_to_your_mac(owner, make, scopes, private_grant, why):
    """Decided: refused for every agent cleared above standard (ADR 0066), as every restricted one was (all goals,
    contacts, or a read grant on a private account). It only ever runs in the runner."""
    assistant = make("Assistant", *scopes)
    if private_grant:
        private = account(owner, "owner@private", "yours")  # yours: private by default
        assert grant(owner, assistant, {"account_id": private["id"], "level": "read"}).status_code == 200
    refused = owner.get(f"{UI}/agents/{assistant.id}/export")
    assert error(refused) == (403, "export_refused")
    assert refused.json()["error"]["message"].startswith(f"{why} so it runs only in the runner")
    narrowed = owner.patch(f"{UI}/agents/{assistant.id}", json={"scopes": ["assigned", "write"], "grants": [], "clearance": "standard", "code": owner.code()})
    assert narrowed.status_code == 200, narrowed.text
    assert owner.get(f"{UI}/agents/{assistant.id}/export").status_code == 200  # cleared for standard only: it exports
