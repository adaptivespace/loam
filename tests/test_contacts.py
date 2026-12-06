"""Contacts: a person, their details, the context of the relationship and a history, with the planner's tags; the
contacts scope for agents; agents change only their own entries; only you delete; tags shared with goals stay while
either carries them. Every name, address and number here is made up."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import BASE, cleared
from loam.http import get_today

API, UI = "/api/v1", "/ui/api"
ANA = {"name": "Ana Novak", "email": "ana@example.org", "phone": "+41 79 000 00 00", "company": "Example AG", "role": "CFO",
       "context_md": "Met at the Q3 offsite. Cares about **clear numbers**.", "tags": ["work", "#Finance"]}


@pytest.fixture(autouse=True)
def today(app):
    app.dependency_overrides[get_today] = lambda: date(2026, 10, 22)


@pytest.fixture
def agent(app, owner):
    """agent(name, *scopes) → a client acting as a new agent with those scopes, through a token of its own."""
    def make(name: str, *scopes: str) -> TestClient:
        made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": name, "scopes": list(scopes)}))
        assert made.status_code == 201, made.text
        c = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {owner.post(f'{UI}/agents/{made.json()['id']}/tokens').json()['token']}"})
        c.id = made.json()["id"]
        return c
    return make


def contact(client, path: str = UI, **fields) -> dict:
    r = client.post(f"{path}/contacts", json=ANA | fields)
    assert r.status_code == 201, r.text
    return r.json()


def entry(client, contact_id: str, text: str, path: str = UI, **fields) -> dict:
    r = client.post(f"{path}/contacts/{contact_id}/history", json={"text": text, **fields})
    assert r.status_code == 201, r.text
    return r.json()


# --- a contact ---------------------------------------------------------------------------------------------


def test_a_contact_has_details_context_and_the_planners_tags(owner):
    ana = contact(owner)
    assert {k: ana[k] for k in ("name", "email", "phone", "company", "role", "context_md", "last_contact", "entry_count", "created_by")} == {
        "name": "Ana Novak", "email": "ana@example.org", "phone": "+41 79 000 00 00", "company": "Example AG", "role": "CFO",
        "context_md": "Met at the Q3 offsite. Cares about **clear numbers**.", "last_contact": None, "entry_count": 0, "created_by": "me"}
    assert ana["tags"] == ["work", "Finance"]  # #work is pinned at setup, so it comes first; the # is optional
    tags = {t["key"]: t for t in owner.get(f"{UI}/tags").json()["tags"]}
    assert (tags["finance"]["count"], tags["finance"]["contact_count"], tags["work"]["contact_count"]) == (0, 1, 1)

    goal = owner.post(f"{UI}/goals", json={"title": "Budget review #finance", "horizon": "week", "date": "2026-10-19"}).json()
    assert goal["tags"] == ["finance"]  # one tag for goals and contacts, shown as goals spell it most
    assert owner.get(f"{UI}/contacts/{ana['id']}").json()["tags"] == ["work", "finance"]

    changed = owner.patch(f"{UI}/contacts/{ana['id']}", json={"role": "CEO", "phone": "", "tags": ["personal"]}).json()
    assert (changed["role"], changed["phone"], changed["tags"]) == ("CEO", None, ["personal"])
    assert owner.get(f"{UI}/contacts/{ana['id']}").json() == changed


def test_a_tag_stays_while_a_goal_or_a_contact_carries_it(owner):
    ana = contact(owner, tags=["lisbon"])
    assert "lisbon" in [t["key"] for t in owner.get(f"{UI}/tags").json()["tags"]]
    goal = owner.post(f"{UI}/goals", json={"title": "Trip #lisbon", "horizon": "month", "date": "2026-11-01"}).json()
    owner.patch(f"{UI}/contacts/{ana['id']}", json={"tags": []})
    assert "lisbon" in [t["key"] for t in owner.get(f"{UI}/tags").json()["tags"]]  # the goal still has it
    owner.patch(f"{UI}/contacts/{ana['id']}", json={"tags": ["lisbon"]})
    owner.patch(f"{UI}/goals/{goal['id']}", json={"title": "Trip", "tags": []})
    assert "lisbon" in [t["key"] for t in owner.get(f"{UI}/tags").json()["tags"]]  # the contact still has it
    assert owner.delete(f"{UI}/contacts/{ana['id']}").status_code == 204
    assert "lisbon" not in [t["key"] for t in owner.get(f"{UI}/tags").json()["tags"]]  # nothing does: gone


def test_purging_deleted_goals_keeps_the_tags_contacts_carry(owner, app):
    from contextlib import closing
    from datetime import timedelta
    from loam import db, goals
    contact(owner, tags=["lisbon"])
    goal = owner.post(f"{UI}/goals", json={"title": "Trip #lisbon", "horizon": "month", "date": "2026-11-01"}).json()
    owner.delete(f"{UI}/goals/{goal['id']}")
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert goals.purge_deleted(conn, timedelta(0)) == 1  # used to fail here once a contact carried the tag
    assert "lisbon" in [t["key"] for t in owner.get(f"{UI}/tags").json()["tags"]]


def test_details_are_checked(owner):
    for bad in ({"name": ""}, {"name": "Ana‮"}, {"email": "not an address"}, {"phone": "call me"}, {"tags": ["2fast"]}, {"nickname": "A"}):
        assert owner.post(f"{UI}/contacts", json=ANA | bad).status_code == 422, bad
    ana = contact(owner)
    for bad in ({"name": None}, {"tags": None}, {"context_md": None}):
        assert owner.patch(f"{UI}/contacts/{ana['id']}", json=bad).status_code == 422, bad
    assert owner.get(f"{UI}/contacts/01JQZ0V3K6Y8J2M4N5P6Q7R8S9").status_code == 404


def test_a_retried_create_with_its_id_makes_one_contact(owner):
    body = ANA | {"id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}
    first, again = owner.post(f"{UI}/contacts", json=body), owner.post(f"{UI}/contacts", json=body)
    assert (first.status_code, again.status_code) == (201, 200) and first.json()["id"] == again.json()["id"]
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == 1


def test_the_list_finds_by_name_company_email_or_phone_and_by_tag_most_recent_first(owner):
    ana = contact(owner)
    ben = contact(owner, name="Ben Ödegaard", email="ben@example.net", company="Nordlicht", phone="", tags=["family"])
    cleo = contact(owner, name="Cleo", email=None, company=None, phone=None, tags=[])
    entry(owner, ben["id"], "Called about the trip", day="2026-10-20")
    entry(owner, ana["id"], "Coffee", day="2026-09-01")
    names = lambda **q: [c["name"] for c in owner.get(f"{UI}/contacts", params=q).json()["contacts"]]  # noqa: E731
    assert names() == ["Ben Ödegaard", "Ana Novak", "Cleo"]  # in touch most recently first, never last
    assert names(q="ödeg") == names(q="ÖDEG") == ["Ben Ödegaard"]
    assert names(q="example") == ["Ben Ödegaard", "Ana Novak"] and names(q="+41 79") == ["Ana Novak"]
    assert names(tag="family") == ["Ben Ödegaard"] and names(tag=["#FAMILY", "finance"]) == ["Ben Ödegaard", "Ana Novak"]
    assert names(limit=1) == ["Ben Ödegaard"]
    assert cleo["email"] is None


# --- the history -------------------------------------------------------------------------------------------


def test_the_history_is_newest_first_and_its_newest_day_is_the_last_contact(owner):
    ana = contact(owner)
    entry(owner, ana["id"], "Met at the offsite", day="2026-07-03")
    today = entry(owner, ana["id"], "Lunch in Bern; she's moving to Lisbon in spring")
    entry(owner, ana["id"], "Sent the deck", day="2026-08-15")
    assert today["day"] == "2026-10-22" and today["author"] == "me"
    days = [e["day"] for e in owner.get(f"{UI}/contacts/{ana['id']}/history").json()["history"]]
    assert days == ["2026-10-22", "2026-08-15", "2026-07-03"]
    got = owner.get(f"{UI}/contacts/{ana['id']}").json()
    assert (got["last_contact"], got["entry_count"]) == ("2026-10-22", 3)

    edited = owner.patch(f"{UI}/history/{today['id']}", json={"day": "2026-10-21", "text": "Lunch in Bern"}).json()
    assert (edited["day"], edited["text"], bool(edited["edited_at"])) == ("2026-10-21", "Lunch in Bern", True)
    assert owner.delete(f"{UI}/history/{today['id']}").status_code == owner.delete(f"{UI}/history/{today['id']}").status_code == 204
    assert owner.get(f"{UI}/contacts/{ana['id']}").json()["last_contact"] == "2026-08-15"
    for bad in ({"text": ""}, {"text": "x" * 2001}, {"day": "2026-13-01", "text": "x"}):
        assert owner.post(f"{UI}/contacts/{ana['id']}/history", json=bad).status_code == 422, bad


def test_the_history_shows_the_latest_20_and_pages_on_from_an_entry(owner):
    """20 by default; `before` an entry's id goes on after it in the history's order (day, then when written), so
    an entry added above it meanwhile is neither shown twice nor skips one, and a backdated one below it comes in its place."""
    ana, bea = contact(owner), contact(owner, name="Bea Muster")
    for i in range(25):  # two a day: the same day orders by when each was written
        entry(owner, ana["id"], f"Entry {i}", day=f"2026-09-{1 + i // 2:02d}")
    every = [e["text"] for e in owner.get(f"{UI}/contacts/{ana['id']}/history", params={"limit": 500}).json()["history"]]
    assert every[:3] == ["Entry 24", "Entry 23", "Entry 22"] and len(every) == 25

    first = owner.get(f"{UI}/contacts/{ana['id']}/history").json()["history"]
    assert [e["text"] for e in first] == every[:20]
    entry(owner, ana["id"], "Today, above the cursor")
    entry(owner, ana["id"], "Backdated, below it", day="2026-08-31")
    rest = owner.get(f"{UI}/contacts/{ana['id']}/history", params={"before": first[-1]["id"]}).json()["history"]
    assert [e["text"] for e in rest] == every[20:] + ["Backdated, below it"]

    assert owner.get(f"{UI}/contacts/{ana['id']}/history", params={"before": entry(owner, bea["id"], "Bea's")["id"]}).status_code == 404
    assert owner.get(f"{UI}/contacts/{ana['id']}/history", params={"limit": 501}).status_code == 422


def test_deleting_a_contact_is_yours_alone_and_takes_its_history(owner, agent):
    assistant = agent("assistant", "read", "write", "contacts")
    ana = contact(owner)
    e = entry(owner, ana["id"], "Coffee")
    assert assistant.delete(f"{API}/contacts/{ana['id']}").status_code == 404  # no such route for a token
    assert owner.delete(f"{UI}/contacts/{ana['id']}").status_code == 204
    assert owner.get(f"{UI}/contacts/{ana['id']}").status_code == 404
    assert owner.patch(f"{UI}/history/{e['id']}", json={"text": "x"}).status_code == 404
    assert owner.delete(f"{UI}/contacts/{ana['id']}").status_code == 204  # a retry is harmless


# --- agents --------------------------------------------------------------------------------------------------


def test_agents_need_the_contacts_scope_on_top_of_read_or_write(owner, agent):
    ana = contact(owner)
    plain = agent("plain", "read", "write")
    for method, path, body in (("GET", "/contacts", None), ("GET", f"/contacts/{ana['id']}", None), ("POST", "/contacts", ANA),
                               ("PATCH", f"/contacts/{ana['id']}", {"role": "x"}), ("GET", f"/contacts/{ana['id']}/history", None),
                               ("POST", f"/contacts/{ana['id']}/history", {"text": "x"})):
        r = plain.request(method, f"{API}{path}", json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (403, "scope"), (method, path)
    reader = agent("reader", "read", "contacts")
    assert reader.get(f"{API}/contacts").json()["contacts"][0]["name"] == "Ana Novak"
    assert reader.post(f"{API}/contacts", json=ANA).status_code == 403  # writing needs write too
    made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "blind", "scopes": ["write", "contacts"]}))
    assert made.status_code == 422 and "Read" in made.json()["error"]["message"]
    assert owner.get(f"{UI}/agents/{reader.id}").json()["scopes"] == ["read", "contacts"]


def test_an_agent_changes_only_the_history_entries_it_wrote(owner, agent):
    assistant = agent("assistant", "read", "write", "contacts")
    ana = contact(assistant, path=API)
    assert (ana["created_by"], ana["created_by_id"]) == ("assistant", assistant.id)
    mine = entry(assistant, ana["id"], "Drafted the follow-up", path=API)
    yours = entry(owner, ana["id"], "Phoned her")
    assert mine["author"] == "assistant"
    assert assistant.patch(f"{API}/history/{mine['id']}", json={"text": "Sent the follow-up"}).status_code == 200
    assert assistant.patch(f"{API}/history/{yours['id']}", json={"text": "x"}).status_code == 403
    assert assistant.delete(f"{API}/history/{yours['id']}").status_code == 403
    assert owner.patch(f"{UI}/history/{mine['id']}", json={"text": "Assistant sent it"}).status_code == 200  # you change any
    assert assistant.patch(f"{API}/contacts/{ana['id']}", json={"context_md": "Prefers email."}).json()["modified_by"] == "assistant"


def test_a_paused_agent_loses_contacts_with_everything_else(owner, agent):
    assistant = agent("assistant", "read", "contacts")
    contact(owner)
    owner.patch(f"{UI}/agents/{assistant.id}", json={"state": "paused"})
    assert assistant.get(f"{API}/contacts").status_code == 403


# --- contacts from notes ----------------------------------------------------------------------------

SHA = "3f2a" + "0" * 36
DAILY = {"kind": "note", "vault_id": 3, "path": "Daily/2026-10-29.md", "sha": SHA}


def moment(client, name: str, text: str = "Agreed to review the Q4 plan", tag: str = "work", source: dict = DAILY, **more):
    return client.post(f"{API}/contacts/moments", json={"name": name, "text": text, "tag": tag, "source": source, **more})


def named(owner, name: str) -> dict:
    """The one contact called `name`, as you see it: a moment's answer names none (ADR 0066)."""
    [found] = [c for c in owner.get(f"{UI}/contacts").json()["contacts"] if c["name"] == name]
    return owner.get(f"{UI}/contacts/{found['id']}").json()


def history(client, contact_id: str, path: str = API) -> list[dict]:
    return client.get(f"{path}/contacts/{contact_id}/history").json()["history"]


def candidates(owner, review_id: int) -> list[dict]:
    """A decision's candidates, as you see them in Needs you: the agent that asked is told none (ADR 0066)."""
    return next(r for r in owner.get(f"{UI}/contact-reviews").json()["reviews"] if r["id"] == review_id)["candidates"]


@pytest.fixture
def curator(agent):
    return agent("curator", "read", "write", "contacts")


def test_a_name_in_a_work_note_makes_a_contact_tagged_work_with_one_entry_and_the_same_note_again_adds_nothing(owner, curator):
    r = moment(curator, "Sarah Chen", email="sarah@example.com", company="Example AG")
    assert r.status_code == 201, r.text
    made = r.json()
    assert made == {"matched": "created", "added": True, "tags_added": ["work"]}  # what happened, no contact's details
    sarah = named(owner, "Sarah Chen")
    assert {k: sarah[k] for k in ("name", "email", "company", "tags", "context_md", "created_by", "entry_count", "sourced_count")} == {
        "name": "Sarah Chen", "email": "sarah@example.com", "company": "Example AG", "tags": ["work"], "context_md": "",
        "created_by": "curator", "entry_count": 1, "sourced_count": 1}
    [first] = history(curator, sarah["id"])
    assert (first["day"], first["author"], first["source"]) == ("2026-10-22", "curator", DAILY)

    again = moment(curator, "Sarah Chen")  # by name now, without the email
    assert again.status_code == 200 and again.json() == {"matched": "name", "added": False, "tags_added": []}
    assert [e["id"] for e in history(curator, sarah["id"])] == [first["id"]]
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == 1
    # The daily note read again later that day: a new blob sha, the same note, the same text: still one entry, its sha the first.
    reread = moment(curator, "Sarah Chen", email="sarah@example.com", source=DAILY | {"sha": "9" * 40}, day="2026-10-23")
    assert reread.status_code == 200 and reread.json()["added"] is False and history(curator, sarah["id"])[0]["source"] == DAILY
    elsewhere = moment(curator, "Sarah Chen", source=DAILY | {"path": "Daily/2026-10-30.md"})  # another note: another entry
    assert elsewhere.status_code == 201
    owner.delete(f"{UI}/history/{next(e['id'] for e in history(curator, sarah['id']) if e['source']['path'] == 'Daily/2026-10-30.md')}")

    other = moment(curator, "sarah chen", text="Sent her the deck", day="2026-10-21")  # another text from the note: another entry
    assert other.status_code == 201 and other.json()["matched"] == "name"
    by_hand = entry(owner, sarah["id"], "Coffee")
    assert by_hand["source"] is None
    yours = owner.get(f"{UI}/contacts/{sarah['id']}/history").json()["history"]
    gone = "The note isn't in loam any more: it was moved and changed, or deleted, or its vault is gone"  # vault 3 isn't in this loam
    assert [(e["text"], e["link"], e["unlinked"]) for e in yours] == [("Coffee", None, None), ("Agreed to review the Q4 plan", None, gone),
                                                                      ("Sent her the deck", None, gone)]
    theirs = curator.get(f"{API}/contacts/{sarah['id']}/history").json()["history"]
    assert all("link" not in e for e in theirs) and theirs[1]["source"] == DAILY  # no link into your browser for an agent
    assert owner.get(f"{UI}/contacts/{sarah['id']}").json()["sourced_count"] == 2


def test_a_name_that_could_be_two_contacts_writes_nothing_and_by_id_the_entry_lands(owner, curator):
    """With ask_owner false, the agent picks: a 409 with the candidates, then the contact by id."""
    novak = contact(owner, email=None, tags=[])
    petrovic = contact(owner, name="Ana Petrović", email=None, tags=[])
    r = moment(curator, "Ana", ask_owner=False)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ambiguous"
    assert [c["name"] for c in r.json()["candidates"]] == ["Ana Novak", "Ana Petrović"]
    for c in (novak, petrovic):
        got = owner.get(f"{UI}/contacts/{c['id']}").json()
        assert (got["entry_count"], got["tags"], got["modified_at"]) == (0, [], c["modified_at"])
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == 2 and owner.get(f"{UI}/contact-reviews").json()["reviews"] == []

    landed = moment(curator, "Ana", contact_id=petrovic["id"])
    assert landed.status_code == 201 and landed.json()["matched"] == "id" and owner.get(f"{UI}/contacts/{petrovic['id']}").json()["tags"] == ["work"]
    assert [e["text"] for e in owner.get(f"{UI}/contacts/{petrovic['id']}/history").json()["history"]] == ["Agreed to review the Q4 plan"]
    assert moment(curator, "Ana", contact_id="01JQZ0V3K6Y8J2M4N5P6Q7R8S9").status_code == 404


def test_an_email_under_another_name_or_a_name_with_another_email_writes_nothing(owner, curator):
    ana = contact(owner, email="office@acme.com", tags=[])
    for name, email in (("Bob Smith", "office@acme.com"), ("Ana Novak", "ana@other.org")):
        r = moment(curator, name, email=email, ask_owner=False)
        assert r.status_code == 409 and [c["id"] for c in r.json()["candidates"]] == [ana["id"]], name
    assert owner.get(f"{UI}/contacts/{ana['id']}").json()["entry_count"] == 0 and len(owner.get(f"{UI}/contacts").json()["contacts"]) == 1
    asked = moment(curator, "Bob Smith", email="office@acme.com")
    assert asked.status_code == 202 and [c["id"] for c in candidates(owner, asked.json()["review_id"])] == [ana["id"]]
    assert moment(curator, "A. Novak", email="OFFICE@acme.com").json()["matched"] == "email"  # a close name agrees


def test_an_agent_has_at_most_fifty_moments_waiting(owner, curator, monkeypatch):
    from loam import contacts
    monkeypatch.setattr(contacts, "REVIEWS_MAX", 2)
    contact(owner, email=None, tags=[])
    first = moment(curator, "Ana N.", text="One", ask_owner=True).json()["review_id"]
    # The same moment on another day, or from the note read again, is the same review.
    assert moment(curator, "Ana N.", text="One", day="2026-10-20", source=DAILY | {"sha": "9" * 40}, ask_owner=True).json()["review_id"] == first
    assert moment(curator, "Ana N.", text="Two", ask_owner=True).status_code == 202
    r = moment(curator, "Ana N.", text="Three", ask_owner=True)
    assert (r.status_code, r.json()["error"]["code"]) == (429, "too_many_reviews")
    assert "pick by contact_id instead, or wait until they've settled some" in r.json()["error"]["message"]
    assert len(owner.get(f"{UI}/contact-reviews").json()["reviews"]) == 2
    owner.post(f"{UI}/contact-reviews/{first}", json={"action": "ignore"})
    assert moment(curator, "Ana N.", text="Three", ask_owner=True).status_code == 202  # room again


def test_every_kind_of_decision_an_agent_has_waiting_counts_toward_its_limit(owner, curator, settings, monkeypatch):
    """REVIEWS_MAX counts the agent's decisions of every kind (ADR 0065), not its matches alone."""
    from contextlib import closing
    from loam import contacts, db
    monkeypatch.setattr(contacts, "REVIEWS_MAX", 2)
    novak = contact(owner, email=None, tags=[])
    assert moment(curator, "Ana N.", text="One").status_code == 202
    with closing(db.connect(settings.db_path)) as c, db.write(c):
        c.execute("INSERT INTO contact_review (kind, author_id, subject_id, changes_json, created_at) VALUES ('change', ?, ?, ?, ?)",
                  (curator.id, novak["id"], '{"email": [null, "ana@example.org"]}', "2026-10-22T00:00:00.000Z"))
    r = moment(curator, "Ana N.", text="Two")
    assert (r.status_code, r.json()["error"]["code"]) == (429, "too_many_reviews")


def test_a_personal_contact_met_in_a_work_note_gets_work_too_and_keeps_personal(owner, curator):
    ana = contact(owner, tags=["personal", "lisbon"], context_md="Old friend from Bern.")
    r = moment(curator, "Ana Novak", text="Presented the Q4 numbers")
    assert r.status_code == 201 and r.json()["tags_added"] == ["work"]
    got = owner.get(f"{UI}/contacts/{ana['id']}").json()
    assert sorted(got["tags"]) == ["lisbon", "personal", "work"]
    assert got["context_md"] == "Old friend from Bern." and got["modified_by"] == "curator"  # context untouched
    assert moment(curator, "Ana Novak", text="Lunch", tag="personal").json()["tags_added"] == []  # has it: nothing to add


def test_logging_a_moment_needs_contacts_and_write(owner, agent):
    contact(owner)
    for scopes in (("read", "write"), ("read", "contacts")):
        r = moment(agent("-".join(scopes), *scopes), "Ana Novak")
        assert (r.status_code, r.json()["error"]["code"]) == (403, "scope"), scopes
    assert owner.get(f"{UI}/contacts").json()["contacts"][0]["entry_count"] == 0


def test_a_moment_and_its_source_are_checked(curator):
    for bad in ({"tag": "family"}, {"tag": None}, {"name": "..."}, {"name": "Ana‮"}, {"text": ""}, {"source": None},
                {"source": {"kind": "url", "id": "https://example.org"}}, {"source": DAILY | {"sha": "abc"}},
                {"source": DAILY | {"path": "Daily/2026-10-29.txt"}}, {"source": DAILY | {"path": "../secrets.md"}},
                {"source": DAILY | {"path": "Daily//x.md"}}, {"source": DAILY | {"extra": 1}}, {"source": {"kind": "note", "vault_id": 3}},
                {"source": {"kind": "message", "id": 0}}, {"source": {"kind": "meeting", "id": "a/b"}},
                {"source": {"kind": "goal", "id": "not-a-goal"}}, {"email": "not an address"}, {"nickname": "A"}):
        r = curator.post(f"{API}/contacts/moments", json={"name": "Ana Novak", "text": "x", "tag": "work", "source": DAILY} | bad)
        assert r.status_code == 422, bad
    for good in ({"kind": "meeting", "id": "00000001-0000-4000-8000-000000000001"},
                 {"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}, {"kind": "goal", "id": "recurrence:01JQZ0V3K6Y8J2M4N5P6Q7R8S9:2026-10-22"}):
        assert moment(curator, "Ana Novak", source=good).status_code == 201, good
    # A message is checked against what the agent may read, not only its shape: linking it keeps it (tests/test_inbound.py)
    assert moment(curator, "Ana Novak", source={"kind": "message", "id": 7}).status_code == 422


def test_matching_folds_case_and_accents_finds_initials_and_never_picks_between_two(owner, app):
    """The rule docs/API.md gives in words, on a fixture set with diacritics, initials and a duplicate name."""
    from contextlib import closing
    from loam import contacts, db
    for name, email in (("Ana Novak", "ana@example.org"), ("Ana Petrović", None), ("Čedomir Đorđević", None), ("Sarah Chen", "sarah@example.com"),
                        ("Sarah Chen", "s.chen@example.net"), ("Jean-Luc Picard", None), ("Zoë Ødegaard", None), ("Guðrún Sæmundsdóttir", None), ("Tom Li", None)):
        contact(owner, name=name, email=email, tags=[])
    cases = [  # (name, email) → how, and the names found; only `email` and `name` with one contact land
        (("ana novák", "ANA@Example.org "), ("email", ["Ana Novak"])),  # the email first, any case
        (("Ana N.", "ana@example.org"), ("email", ["Ana Novak"])),  # with a close name
        (("Bob Smith", "ana@example.org"), ("differs", ["Ana Novak"])),  # another name: a candidate, never the contact
        (("Ana Novak", "ana@other.org"), ("differs", ["Ana Novak"])),  # her name, another email: a candidate too
        (("Ana Petrović", "ana.p@example.org"), ("name", ["Ana Petrović"])),  # her name, and no email kept: her
        (("Sarah Chen", "s.chen@example.net"), ("email", ["Sarah Chen"])),  # the duplicate name told apart by email
        (("ana NOVÁK", None), ("name", ["Ana Novak"])),
        (("Cedomir Dordevic", None), ("name", ["Čedomir Đorđević"])),  # strokes too: Đ is D
        (("Gudrun Saemundsdottir", None), ("name", ["Guðrún Sæmundsdóttir"])),  # ð is d, æ is ae
        (("Zoe Odegaard", None), ("name", ["Zoë Ødegaard"])),
        (("Jean Luc Picard", None), ("name", ["Jean-Luc Picard"])),  # punctuation aside
        (("Sarah Chen", None), ("name", ["Sarah Chen", "Sarah Chen"])),  # two: ambiguous
        (("Sarah Chen", "nobody@example.com"), ("differs", ["Sarah Chen", "Sarah Chen"])),
        (("Ana", None), ("close", ["Ana Novak", "Ana Petrović"])),  # a word less
        (("Ana N.", None), ("close", ["Ana Novak"])),  # an initial
        (("A. Petrovic", None), ("close", ["Ana Petrović"])),
        (("C. Đ.", None), ("close", ["Čedomir Đorđević"])),
        (("Ana Maria Novak", None), ("close", ["Ana Novak"])),  # a word more
        (("Ana Novac", None), ("close", ["Ana Novak"])),  # a letter off
        (("Sara Chen", None), ("close", ["Sarah Chen", "Sarah Chen"])),
        (("Ana Smith", None), ("none", [])),  # another word: someone else
        (("Novakova", None), ("none", [])),
        (("Cedomir Djordjevic", None), ("none", [])),  # two letters off
        (("Tom Lu", None), ("none", [])),  # a short word a letter off: someone else
        (("T. Li", None), ("close", ["Tom Li"])),  # an initial still is
    ]
    with closing(db.connect(app.state.settings.db_path)) as conn:
        for (name, email), want in cases:
            how, found = contacts.match(conn, name, email)
            assert (how, [r["name"] for r in found]) == want, name


def test_close_never_counts_a_short_word_a_letter_off():
    """A word of one or two letters is the same as the other's, or its initial, never a letter off; longer words
    still are. The rule `match` and the duplicate check share."""
    from loam import contacts
    cases = [
        ("A. Smith", "B. Smith", False), ("Tom Li", "Tom Lu", False), ("Jo Kim", "Bo Kim", False),  # the issue's
        ("Sam Le", "Sam Lee", False), ("Li Wei", "Lu Wei", False), ("A", "B", False),
        ("A. Smith", "Ana Smith", True), ("Ana S.", "Ana Smith", True), ("C. Đ.", "Čedomir Đorđević", True),  # initials
        ("A. Li", "Ana Li", True), ("A. Li", "Ana Lu", False),
        ("Ana Novac", "Ana Novak", True), ("Ana", "Anna", True), ("Sara Chen", "Sarah Chen", True), ("Sam Lee", "Sam Lees", True),  # still close
        ("Tom Li", "Tom", True), ("Tom Li", "Tom Li Wei", True),  # a word more, short or not
        ("Ana Smith", "Ana Novak", False), ("Cedomir Djordjevic", "Cedomir Dordevic", False),
    ]
    for a, b, want in cases:
        assert contacts.close(contacts.fold(a), contacts.fold(b)) is want, (a, b)
        assert contacts.close(contacts.fold(b), contacts.fold(a)) is want, (b, a)


def test_ambiguous_left_to_you_waits_in_your_inbox_until_you_add_create_or_ignore(owner, curator, agent):
    novak = contact(owner, email=None, tags=["personal"])
    petrovic = contact(owner, name="Ana Petrović", email=None, tags=[])
    meeting = {"kind": "meeting", "id": "00000001-0000-4000-8000-000000000001"}
    asked = moment(curator, "Ana N.", text="Asked about the budget", source=meeting, ask_owner=True)
    assert asked.status_code == 202 and [c["name"] for c in candidates(owner, asked.json()["review_id"])] == ["Ana Novak"]
    assert moment(curator, "Ana N.", text="Asked about the budget", source=meeting, ask_owner=True).json()["review_id"] == asked.json()["review_id"]
    assert owner.get(f"{UI}/contacts/{novak['id']}").json()["entry_count"] == 0  # nothing written yet
    two = moment(curator, "Ana", text="Joined the call", source={"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}, ask_owner=True).json()["review_id"]
    three = moment(curator, "Ana", text="Sent a card", tag="personal", source={"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"},
                   ask_owner=True).json()["review_id"]
    assert curator.get(f"{API}/contact-reviews").status_code == 404  # yours alone

    waiting = owner.get(f"{UI}/contact-reviews").json()["reviews"]
    assert [r["id"] for r in waiting] == [asked.json()["review_id"], two, three]
    first = waiting[0]
    assert {k: first[k] for k in ("kind", "name", "text", "day", "tag", "source", "link", "author", "outcome", "note")} == {
        "kind": "match", "name": "Ana N.", "text": "Asked about the budget", "day": "2026-10-22", "tag": "work", "source": meeting,
        "link": None, "author": "curator", "outcome": None, "note": None}
    assert [c["name"] for c in waiting[1]["candidates"]] == ["Ana Novak", "Ana Petrović"]

    # Add it to Ana Novak: the entry lands there, in the curator's name, and #work is added.
    for bad in ({"action": "add"}, {"action": "add", "contact_id": petrovic["id"]}, {"action": "merge"}):
        assert owner.post(f"{UI}/contact-reviews/{first['id']}", json=bad).status_code == 422, bad
    added = owner.post(f"{UI}/contact-reviews/{first['id']}", json={"action": "add", "contact_id": novak["id"]})
    assert added.status_code == 200 and (added.json()["outcome"], added.json()["contact_id"]) == ("added", novak["id"])
    history = owner.get(f"{UI}/contacts/{novak['id']}/history").json()["history"]
    assert [(e["text"], e["author"], e["source"]) for e in history] == [("Asked about the budget", "curator", meeting)]
    assert sorted(owner.get(f"{UI}/contacts/{novak['id']}").json()["tags"]) == ["personal", "work"]
    again = owner.post(f"{UI}/contact-reviews/{first['id']}", json={"action": "add", "contact_id": novak["id"]})
    assert again.status_code == 200 and len(owner.get(f"{UI}/contacts/{novak['id']}/history").json()["history"]) == 1  # a retry
    assert owner.post(f"{UI}/contact-reviews/{first['id']}", json={"action": "ignore"}).json()["error"]["code"] == "settled"

    # Create: a new contact, created by the curator. Ignore: nothing.
    made = owner.post(f"{UI}/contact-reviews/{two}", json={"action": "create"}).json()
    ana = owner.get(f"{UI}/contacts/{made['contact_id']}").json()
    assert (ana["name"], ana["tags"], ana["created_by"], ana["entry_count"]) == ("Ana", ["work"], "curator", 1)
    for bad in ({"action": "ignore", "note": "two\nlines"}, {"action": "ignore", "note": "x" * 301}, {"action": "ignore", "note": ""},
                {"action": "create", "note": "a note goes with ignore only"}):
        assert owner.post(f"{UI}/contact-reviews/{three}", json=bad).status_code == 422, bad
    ignored = owner.post(f"{UI}/contact-reviews/{three}", json={"action": "ignore", "note": "A neighbour, not a contact"}).json()
    assert (ignored["outcome"], ignored["note"]) == ("ignored", "A neighbour, not a contact")
    assert owner.get(f"{UI}/contact-reviews").json()["reviews"] == []
    settled = owner.get(f"{UI}/contact-reviews", params={"state": "settled"}).json()["reviews"]
    assert [(r["id"], r["outcome"]) for r in settled] == [(three, "ignored"), (two, "created"), (first["id"], "added")]
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == 3
    assert owner.post(f"{UI}/contact-reviews/999", json={"action": "ignore"}).status_code == 404


def test_by_default_an_ambiguous_moment_waits_for_you_and_the_agent_is_told_not_to_create_it(owner, curator):
    contact(owner, email=None, tags=[])
    asked = moment(curator, "Ana N.")
    assert asked.status_code == 202, asked.text
    assert set(asked.json()) == {"review_id", "message"}  # no candidate: they're yours to see (ADR 0066)
    assert "you aren't told" in asked.json()["message"] and "Don't create this contact or add this entry yourself" in asked.json()["message"]
    assert owner.get(f"{UI}/contact-reviews").json()["reviews"][0]["id"] == asked.json()["review_id"]


def test_by_id_while_the_same_moment_waits_for_you_is_409_waiting_and_writes_nothing(owner, curator):
    """An agent can't go round your decision by picking the contact itself, while you're deciding or once you have."""
    novak = contact(owner, email=None, tags=[])
    review = moment(curator, "Ana N.").json()["review_id"]
    r = moment(curator, "Ana N.", contact_id=novak["id"])
    assert (r.status_code, r.json()["error"]["code"], r.json()["review_id"]) == (409, "waiting", review)
    assert owner.get(f"{UI}/contacts/{novak['id']}").json()["entry_count"] == 0
    # Another moment by id lands as before; this one, once you ignored it, answers your decision and writes nothing.
    assert moment(curator, "Ana N.", text="Another thing", contact_id=novak["id"]).status_code == 201
    owner.post(f"{UI}/contact-reviews/{review}", json={"action": "ignore"})
    r = moment(curator, "Ana N.", contact_id=novak["id"])
    assert r.status_code == 200 and r.json() == {"matched": "owner", "added": False, "tags_added": [], "ignored": True}
    assert owner.get(f"{UI}/contacts/{novak['id']}").json()["entry_count"] == 1  # "Another thing" only


def test_an_agents_create_while_its_match_for_that_name_waits_is_409_waiting_and_writes_nothing(owner, curator, agent):
    """Create_contact is the other way round a decision that waits for you; only that agent's, only that name
    (folded), only while it waits. Your own creates are never refused."""
    contact(owner, email=None, tags=[])
    review = moment(curator, "Ana N.").json()["review_id"]
    before = len(owner.get(f"{UI}/contacts").json()["contacts"])
    for name in ("Ana N.", "ANA n", "Àna N"):  # any case, accents and punctuation aside
        r = curator.post(f"{API}/contacts", json={"name": name})
        assert (r.status_code, r.json()["error"]["code"], r.json()["review_id"]) == (409, "waiting", review), name
        assert "the same contact_moment again answers their decision" in r.json()["error"]["message"]
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == before  # nothing written
    assert curator.post(f"{API}/contacts", json={"name": "Bea Rossi"}).status_code == 201  # another name
    assert agent("scribe", "read", "write", "contacts").post(f"{API}/contacts", json={"name": "Ana N."}).status_code == 201  # another agent
    assert owner.post(f"{UI}/contacts", json={"name": "Ana N."}).status_code == 201  # you
    # A retry of an id already made answers that contact, waiting or not: the id is checked first.
    ulid = "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"
    assert curator.post(f"{API}/contacts", json={"name": "Ana N.", "id": ulid}).status_code == 409
    assert owner.post(f"{UI}/contacts", json={"name": "Ana N.", "id": ulid}).status_code == 201
    r = curator.post(f"{API}/contacts", json={"name": "Ana N.", "id": ulid})
    assert (r.status_code, r.json()["id"]) == (200, ulid)
    owner.post(f"{UI}/contact-reviews/{review}", json={"action": "ignore"})
    assert curator.post(f"{API}/contacts", json={"name": "Ana N."}).status_code == 201  # settled: as before


def test_your_own_create_is_never_refused_even_while_a_match_of_yours_waits(owner):
    contact(owner, email=None, tags=[])
    asked = owner.post(f"{UI}/contacts/moments", json={"name": "Ana N.", "text": "Met at the fair", "tag": "work", "source": DAILY})
    assert asked.status_code == 202 and owner.get(f"{UI}/contact-reviews").json()["reviews"][0]["author"] == "me"
    assert owner.post(f"{UI}/contacts", json={"name": "Ana N."}).status_code == 201


def test_a_moment_you_settled_asked_again_answers_your_decision_in_the_usual_shape_never_your_note(owner, curator, agent):
    novak = contact(owner, email=None, tags=[])
    contact(owner, name="Ana Petrović", email=None, tags=[])
    asks = {text: moment(curator, "Ana", text=text).json()["review_id"] for text in ("Added", "Created", "Ignored")}
    owner.post(f"{UI}/contact-reviews/{asks['Added']}", json={"action": "add", "contact_id": novak["id"]})
    made = owner.post(f"{UI}/contact-reviews/{asks['Created']}", json={"action": "create"}).json()["contact_id"]
    owner.post(f"{UI}/contact-reviews/{asks['Ignored']}", json={"action": "ignore", "note": "Only my note says platypus"})

    added = moment(curator, "Ana", text="Added", day="2026-10-23")  # another day: the same moment
    assert added.status_code == 200, added.text
    body = added.json()
    assert body == {"matched": "owner", "added": False, "tags_added": [], "ignored": False}  # where it landed is yours to see
    assert [(e["text"], e["author"]) for e in history(owner, novak["id"], UI)] == [("Added", "curator")]
    # "Ana" is now a contact of its own (you made one), which matching alone would find for "Added" too: your decision
    # comes first. The one you made answers "Created"; deleted, matching takes over again.
    created = moment(curator, "Ana", text="Created")
    assert (created.status_code, created.json()["matched"]) == (200, "owner") and history(owner, made, UI)[0]["text"] == "Created"
    owner.delete(f"{UI}/contacts/{made}")
    assert moment(curator, "Ana", text="Created").status_code == 202
    ignored = moment(curator, "Ana", text="Ignored")
    assert ignored.status_code == 200 and ignored.json() == {"matched": "owner", "added": False, "tags_added": [], "ignored": True}
    assert "platypus" not in ignored.text
    assert owner.get(f"{UI}/contacts/{novak['id']}").json()["entry_count"] == 1
    assert [r["text"] for r in owner.get(f"{UI}/contact-reviews").json()["reviews"]] == ["Created"]  # asked anew, above
    # Another agent asking the same is asked anew: the decision was on the curator's moment.
    other = agent("other", "read", "write", "contacts")
    assert moment(other, "Ana", text="Ignored").status_code == 202


def test_a_decision_settled_over_30_days_ago_is_asked_again(owner, curator, settings):
    from contextlib import closing
    from loam import db
    contact(owner, email=None, tags=[])
    contact(owner, name="Ana Petrović", email=None, tags=[])
    review = moment(curator, "Ana").json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{review}", json={"action": "ignore"})
    with closing(db.connect(settings.db_path)) as c, db.write(c):
        c.execute("UPDATE contact_review SET settled_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (review,))
    again = moment(curator, "Ana")
    assert again.status_code == 202 and again.json()["review_id"] != review


def test_a_candidate_deleted_meanwhile_drops_out_of_the_review(owner, curator):
    novak = contact(owner, email=None, tags=[])
    review = moment(curator, "Ana N.", ask_owner=True).json()["review_id"]
    owner.delete(f"{UI}/contacts/{novak['id']}")
    assert owner.get(f"{UI}/contact-reviews").json()["reviews"][0]["candidates"] == []
    assert owner.post(f"{UI}/contact-reviews/{review}", json={"action": "add", "contact_id": novak["id"]}).status_code == 404
    assert owner.post(f"{UI}/contact-reviews/{review}", json={"action": "create"}).json()["outcome"] == "created"


def test_a_meeting_opens_at_its_note_and_a_message_on_its_channel_while_loam_has_them(owner, curator, app):
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Meetings', 'read', 'x', 'x')").lastrowid
        notes = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'notes', 'Notes')", (vault,)).lastrowid
        conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at, data_json) VALUES (?, ?, 'note', 't', 'h', 'x', ?)",
                     (notes, "Meetings/2026-10-20 Standup.md", '{"frontmatter": {"granola_id": "00000001-0000-4000-8000-000000000001"}}'))
        account = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('email', 'Mail', 'read', 'x', 'x')").lastrowid
        inbox = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'INBOX', 'Inbox')", (account,)).lastrowid
        message = conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at) VALUES (?, 'm1', 'message', 't', 'h', 'x')",
                               (inbox,)).lastrowid
    sources = [{"kind": "meeting", "id": "00000001-0000-4000-8000-000000000001"}, {"kind": "message", "id": message},
               {"kind": "meeting", "id": "00000002-0000-4000-8000-000000000002"}, {"kind": "message", "id": message + 1},
               {"kind": "goal", "id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}]
    for n, source in enumerate(sources):  # a message by you: an agent may link only one it may read, and this one has no account
        by = owner.post(f"{UI}/contacts/moments", json={"name": "Ana Novak", "text": f"Moment {n}", "tag": "work", "source": source}) \
            if source["kind"] == "message" else moment(curator, "Ana Novak", text=f"Moment {n}", source=source)
        assert by.status_code == 201, by.text
    ana = owner.get(f"{UI}/contacts").json()["contacts"][0]
    entries = {e["text"]: (e["link"], e["unlinked"]) for e in owner.get(f"{UI}/contacts/{ana['id']}/history").json()["history"]}
    assert entries == {  # a message opens in the message view; every entry that opens nowhere says why, but a goal (the board)
        "Moment 0": (f"#/knowledge/{vault}/n/Meetings%2F2026-10-20%20Standup.md", None), "Moment 1": (f"#/messages/{message}", None),
        "Moment 2": (None, "No note in your vaults was filed from this meeting yet"),
        "Moment 3": (None, "loam no longer has this message (past its 30 days, or deleted at the source), and no copy was kept"),
        "Moment 4": (None, None)}


def test_a_note_source_links_to_the_note_where_it_is_now(owner, curator, app):
    """A note moved since (its path gone, the same blob at another path) opens there; one gone says why."""
    from contextlib import closing
    from loam import db
    sha = "a" * 40
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        vault = conn.execute("INSERT INTO integration (kind, name, permission, created_at, modified_at) VALUES ('vault', 'Personal', 'read', 'x', 'x')").lastrowid
        notes = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'notes', 'Notes')", (vault,)).lastrowid
        conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at, etag) VALUES (?, ?, 'note', 't', 'h', 'x', ?)",
                     (notes, "People/Ana.md", sha))
        conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, fetched_at, etag) VALUES (?, ?, 'note', 't', 'h', 'x', ?)",
                     (notes, "Archive/2026-10-20.md", "b" * 40))
    for n, (path, version) in enumerate([("People/Ana.md", sha), ("Daily/2026-10-20.md", "b" * 40), ("Daily/Gone.md", "c" * 40)]):
        assert moment(curator, "Ana Novak", text=f"Note {n}", source={"kind": "note", "vault_id": vault, "path": path, "sha": version}).status_code == 201
    ana = owner.get(f"{UI}/contacts").json()["contacts"][0]
    entries = {e["text"]: (e["link"], e["unlinked"]) for e in owner.get(f"{UI}/contacts/{ana['id']}/history").json()["history"]}
    assert entries == {"Note 0": (f"#/knowledge/{vault}/n/People%2FAna.md", None),
                       "Note 1": (f"#/knowledge/{vault}/n/Archive%2F2026-10-20.md", None),  # moved: the same blob, elsewhere
                       "Note 2": (None, "The note isn't in loam any more: it was moved and changed, or deleted, or its vault is gone")}


def test_a_contact_made_from_a_note_with_an_email_makes_that_sender_known(owner, curator, app):
    """ADR 0009, as for any contact: nothing new."""
    from contextlib import closing
    from loam import db, inbound
    moment(curator, "Sarah Chen", email="Sarah@Example.com")
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert inbound.label("sarah@example.com", False, frozenset(), inbound._known(conn, "email")) == "known"


def test_the_migration_adds_source_and_leaves_every_entry_as_it_was(tmp_path):
    from contextlib import closing
    from loam import db
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        assert db.migrate(c, upto=47) == 47
        c.execute("INSERT INTO contact (id, name, created_at, modified_at, created_by_id, modified_by_id) VALUES ('c1', 'Ana', 'x', 'x', 0, 0)")
        c.execute("INSERT INTO contact_entry (id, contact_id, day, text, author_id, created_at) VALUES ('e1', 'c1', '2026-10-01', 'Coffee', 0, 'x')")
        c.commit()
        before = [tuple(r) for r in c.execute("SELECT * FROM contact_entry")]
        assert db.migrate(c) >= 48
        assert [tuple(r)[:-2] for r in c.execute("SELECT * FROM contact_entry")] == before
        assert tuple(c.execute("SELECT source, source_key FROM contact_entry").fetchone()) == (None, None)



def test_the_decisions_migration_keeps_every_moment_its_id_its_outcome_and_the_sequence(tmp_path):
    """Migration 117 (ADR 0065) rebuilds contact_review: every row is a `match` as it was, its landed contact still
    `contact_id`, and an id handed out once (deleted since) is never handed out again."""
    from contextlib import closing
    from loam import db
    with closing(db.connect(str(tmp_path / "t.db"))) as c:
        db.migrate(c, upto=116)
        insert = ("INSERT INTO contact_review (moment_json, candidates_json, author_id, created_at, outcome, contact_id, settled_at)"
                  " VALUES (?, ?, ?, ?, ?, ?, ?)")
        c.execute(insert, ('{"name":"Ana"}', '["c1","c2"]', 1, "2026-11-01T00:00:00.000Z", None, None, None))
        c.execute(insert, ('{"name":"Ana N."}', '["c1"]', 2, "2026-11-02T00:00:00.000Z", "added", "c1", "2026-11-03T00:00:00.000Z"))
        c.execute(insert, ('{"name":"Bo"}', '[]', 1, "2026-11-04T00:00:00.000Z", None, None, None))
        c.execute("DELETE FROM contact_review WHERE id = 3")
        c.commit()
        cols = "id, moment_json, candidates_json, author_id, created_at, outcome, contact_id, settled_at"
        before = [tuple(r) for r in c.execute(f"SELECT {cols} FROM contact_review ORDER BY id")]
        db.migrate(c)
        after = c.execute(f"SELECT {cols}, kind, subject_id, other_id, changes_json, rule, reason, note, run_id FROM contact_review ORDER BY id").fetchall()
        assert [tuple(r)[:8] for r in after] == before
        assert {tuple(r)[8:] for r in after} == {("match", None, None, None, None, None, None, None)}
        c.execute(insert, ('{"name":"Cy"}', '[]', 1, "2026-11-05T00:00:00.000Z", None, None, None))
        assert c.execute("SELECT max(id) FROM contact_review").fetchone()[0] == 4
        for bad in ("INSERT INTO contact_review (kind, author_id, created_at) VALUES ('match', 1, 'x')",  # a match needs its moment
                    "INSERT INTO contact_review (kind, author_id, created_at, subject_id, other_id, reason) VALUES ('merge', 1, 'x', 'b', 'a', 'r')",
                    "INSERT INTO contact_review (moment_json, candidates_json, author_id, created_at, outcome) VALUES ('{}', '[]', 1, 'x', 'added')",
                    "INSERT INTO contact_review (moment_json, candidates_json, author_id, created_at, outcome, settled_at, note)"
                    " VALUES ('{}', '[]', 1, 'x', 'added', 'x', 'a note goes with ignored only')"):
            with pytest.raises(Exception, match="CHECK constraint failed"):
                c.execute(bad)


def test_a_decision_asked_in_a_run_keeps_the_run(app, owner, curator, settings, monkeypatch):
    """The run that asked is kept on the decision, for the record (ADR 0065), as run_changes keeps it."""
    from contextlib import closing
    from loam import db, secrets
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)  # so the agent can start a run
    monkeypatch.setattr(secrets, "_known", set())
    contact(owner, email=None, tags=[])
    review = moment(curator, "Ana N.", text="Outside a run").json()["review_id"]
    with closing(db.connect(settings.db_path)) as c:
        assert c.execute("SELECT run_id FROM contact_review WHERE id = ?", (review,)).fetchone()[0] is None
    from test_mcp import run_as
    orchestrator = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {owner.post(f'{UI}/orchestrator/tokens').json()['token']}"})
    run = run_as(app, owner, orchestrator, curator)
    asked = run.post(f"{API}/contacts/moments", json={"name": "Ana N.", "text": "In a run", "tag": "work", "source": DAILY})
    assert asked.status_code == 202, asked.text
    with closing(db.connect(settings.db_path)) as c:
        assert c.execute("SELECT run_id FROM contact_review WHERE id = ?", (asked.json()["review_id"],)).fetchone()[0] == run.run_id


# --- held changes (ADR 0065) ------------------------------------------------------------------------------------


def held(owner) -> list[dict]:
    return [r for r in owner.get(f"{UI}/contact-reviews").json()["reviews"] if r["kind"] == "change"]


def test_an_agents_additions_apply_at_once_and_its_overwrites_and_removals_wait_for_you(owner, curator):
    ana = contact(owner, phone=None, role=None, context_md="Met at the offsite.", tags=["work"])
    adds = curator.patch(f"{API}/contacts/{ana['id']}", json={"phone": "+41 79 000 00 00", "role": "CFO", "tags": ["work", "finance"],
                                                              "context_md": "Met at the offsite.  \nLikes clear numbers."})
    assert adds.status_code == 200 and "held" not in adds.json(), adds.text
    got = adds.json()
    assert (got["phone"], got["role"], sorted(got["tags"]), got["modified_by"]) == ("+41 79 000 00 00", "CFO", ["finance", "work"], "curator")
    same_address = curator.patch(f"{API}/contacts/{ana['id']}", json={"email": "ANA@example.org"})  # another case: the same address
    assert same_address.status_code == 200 and same_address.json()["email"] == "ANA@example.org"
    assert held(owner) == []

    # Overwrites and removals wait, as one decision; what adds in the same call is written; what's the same is nothing.
    r = curator.patch(f"{API}/contacts/{ana['id']}", json={"name": "Ana Novak", "email": "ana.novak@example.org", "company": None,
                                                           "context_md": "Rewritten.", "tags": ["work"], "phone": "+41 79 000 00 00"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["held"]["fields"] == ["email", "company", "context_md", "tags"] and "aren't told" in body["held"]["message"]
    assert (body["email"], body["company"], body["context_md"], sorted(body["tags"])) == (
        "ANA@example.org", "Example AG", "Met at the offsite.  \nLikes clear numbers.", ["finance", "work"])
    [change] = held(owner)
    assert (change["id"], change["author"], change["contact"], change["stale"]) == (body["held"]["review_id"], "curator",
                                                                                     {"id": ana["id"], "name": "Ana Novak"}, False)
    assert [(c["field"], c["before"], c["after"]) for c in change["changes"]] == [
        ("email", "ANA@example.org", "ana.novak@example.org"), ("company", "Example AG", None),
        ("context_md", "Met at the offsite.  \nLikes clear numbers.", "Rewritten."), ("tags", body["tags"], ["work"])]  # as the contact lists them
    # What only looks like an addition waits: a context that runs on into its last word, a combining mark on its last
    # letter, an address made longer; and an email "in another case" that's a lookalike (the Kelvin sign casefolds to k).
    bob = contact(owner, name="Bob Smith", email="kate@example.org", context_md="Fee: EUR 100", tags=[])
    for looks_like in ({"context_md": "Fee: EUR 1000"}, {"context_md": "Fee: EUR 100\u0338"}, {"context_md": "Fee: EUR 100.evil.test"},
                   {"email": "\u212aate@example.org"}, {"email": "kate@example.org.evil.test"}):
        r = curator.patch(f"{API}/contacts/{bob['id']}", json=looks_like)
        assert r.status_code == 202 and r.json()["held"]["fields"] == list(looks_like), looks_like
    assert owner.get(f"{UI}/contacts/{bob['id']}").json()["context_md"] == "Fee: EUR 100"
    after_a_blank = curator.patch(f"{API}/contacts/{bob['id']}", json={"context_md": "Fee: EUR 100\nPaid in March."})
    assert after_a_blank.status_code == 200 and after_a_blank.json()["context_md"] == "Fee: EUR 100\nPaid in March."
    owner.delete(f"{UI}/contacts/{bob['id']}")
    # A name an agent changes waits too, by itself: one more decision.
    assert curator.patch(f"{API}/contacts/{ana['id']}", json={"name": "Ana Novak-Ruiz"}).status_code == 202
    assert len(held(owner)) == 2 and owner.get(f"{UI}/contacts/{ana['id']}").json()["name"] == "Ana Novak"
    # Yours never wait.
    mine = owner.patch(f"{UI}/contacts/{ana['id']}", json={"company": "Example SA", "tags": []})
    assert mine.status_code == 200 and "held" not in mine.json() and mine.json()["company"] == "Example SA"
    stale = next(c for c in held(owner) if c["id"] == change["id"])
    assert stale["stale"] is True and [c["now"] for c in stale["changes"]][1] == "Example SA"
    assert stale["changed_since"] == ["company", "tags"]  # you took the tags off too; the email and the context hold


def test_an_agent_may_hold_its_whole_change_with_ask_owner(owner, curator):
    ana = contact(owner, phone=None)
    r = curator.patch(f"{API}/contacts/{ana['id']}", json={"phone": "+41 79 000 00 00", "ask_owner": True})
    assert r.status_code == 202 and r.json()["held"]["fields"] == ["phone"] and r.json()["phone"] is None
    assert owner.patch(f"{UI}/contacts/{ana['id']}", json={"phone": "+41 79 111 11 11", "ask_owner": True}).status_code == 200  # yours: written


def test_apply_writes_as_the_agent_only_while_the_contact_holds_what_it_held_then_it_is_stale(owner, curator):
    ana = contact(owner)
    first = curator.patch(f"{API}/contacts/{ana['id']}", json={"email": "ana.novak@example.org"}).json()["held"]["review_id"]
    second = curator.patch(f"{API}/contacts/{ana['id']}", json={"company": "Example SA", "role": "Head of finance"}).json()["held"]["review_id"]
    assert owner.post(f"{UI}/contact-reviews/{first}", json={"action": "apply", "note": "no"}).status_code == 422  # a note goes with dismiss
    assert owner.post(f"{UI}/contact-reviews/{first}", json={"action": "add", "contact_id": ana["id"]}).status_code == 422  # a moment's
    applied = owner.post(f"{UI}/contact-reviews/{first}", json={"action": "apply"})
    assert applied.status_code == 200 and applied.json()["outcome"] == "applied"
    got = owner.get(f"{UI}/contacts/{ana['id']}").json()
    assert (got["email"], got["modified_by"]) == ("ana.novak@example.org", "curator")
    assert owner.post(f"{UI}/contact-reviews/{first}", json={"action": "apply"}).status_code == 200  # a retry
    # You change the company meanwhile: the second no longer applies, all of it.
    owner.patch(f"{UI}/contacts/{ana['id']}", json={"company": "Example GmbH"})
    r = owner.post(f"{UI}/contact-reviews/{second}", json={"action": "apply"})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale")
    got = owner.get(f"{UI}/contacts/{ana['id']}").json()
    assert (got["company"], got["role"]) == ("Example GmbH", "CFO")
    assert held(owner) == [] and owner.post(f"{UI}/contact-reviews/{second}", json={"action": "dismiss"}).json()["error"]["code"] == "stale"
    # The agent asking again, the contact as it is now: a new decision.
    again = curator.patch(f"{API}/contacts/{ana['id']}", json={"company": "Example SA", "role": "Head of finance"})
    assert again.status_code == 202 and again.json()["held"]["review_id"] != second


def test_the_same_change_waiting_is_one_and_one_you_dismissed_is_refused_for_30_days(owner, curator, settings):
    from contextlib import closing
    from loam import db
    ana = contact(owner, phone=None)
    change = {"email": "ana.novak@example.org", "phone": "+41 79 000 00 00"}
    first = curator.patch(f"{API}/contacts/{ana['id']}", json=change).json()["held"]["review_id"]
    assert curator.patch(f"{API}/contacts/{ana['id']}", json=change).json()["held"]["review_id"] == first
    owner.patch(f"{UI}/contacts/{ana['id']}", json={"phone": None})  # you take the phone off again
    for bad in ({"action": "dismiss", "note": "two\nlines"}, {"action": "dismiss", "note": "x" * 301}):
        assert owner.post(f"{UI}/contact-reviews/{first}", json=bad).status_code == 422
    dismissed = owner.post(f"{UI}/contact-reviews/{first}", json={"action": "dismiss", "note": "Her work address stays"}).json()
    assert (dismissed["outcome"], dismissed["note"]) == ("dismissed", "Her work address stays")
    r = curator.patch(f"{API}/contacts/{ana['id']}", json=change)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "dismissed")
    assert owner.get(f"{UI}/contacts/{ana['id']}").json()["phone"] is None  # the call is one decision: its phone isn't written either
    with closing(db.connect(settings.db_path)) as c, db.write(c):
        c.execute("UPDATE contact_review SET settled_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (first,))
    assert curator.patch(f"{API}/contacts/{ana['id']}", json=change).status_code == 202


def test_held_changes_count_toward_the_agents_limit_with_their_own_advice(owner, curator, monkeypatch):
    from loam import contacts
    monkeypatch.setattr(contacts, "REVIEWS_MAX", 1)
    ana = contact(owner, phone=None)
    assert curator.patch(f"{API}/contacts/{ana['id']}", json={"email": "one@example.org"}).status_code == 202
    r = curator.patch(f"{API}/contacts/{ana['id']}", json={"email": "two@example.org", "phone": "+41 79 000 00 00"})
    assert (r.status_code, r.json()["error"]["code"]) == (429, "too_many_reviews") and "send only what adds" in r.json()["error"]["message"]
    assert owner.get(f"{UI}/contacts/{ana['id']}").json()["phone"] is None


def test_deleting_a_contact_settles_its_held_changes_stale(owner, curator):
    ana = contact(owner)
    review = curator.patch(f"{API}/contacts/{ana['id']}", json={"email": "ana.novak@example.org"}).json()["held"]["review_id"]
    owner.delete(f"{UI}/contacts/{ana['id']}")
    assert held(owner) == []
    settled = owner.get(f"{UI}/contact-reviews", params={"state": "settled"}).json()["reviews"]
    assert [(r["id"], r["outcome"], r["contact"]) for r in settled] == [(review, "stale", None)]


def test_a_change_that_all_waits_records_no_run_change(app, owner, curator, settings, monkeypatch):
    from contextlib import closing
    from loam import db, secrets
    from test_mcp import run_as
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
    monkeypatch.setattr(secrets, "_known", set())
    ana = contact(owner, phone=None)
    orchestrator = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {owner.post(f'{UI}/orchestrator/tokens').json()['token']}"})
    run = run_as(app, owner, orchestrator, curator)
    assert run.patch(f"{API}/contacts/{ana['id']}", json={"email": "ana.novak@example.org"}).status_code == 202
    def changed() -> list[tuple]:
        with closing(db.connect(settings.db_path)) as c:
            return [tuple(r) for r in c.execute("SELECT kind, ref FROM run_change WHERE run_id = ?", (run.run_id,))]
    assert changed() == []
    with closing(db.connect(settings.db_path)) as c:
        assert c.execute("SELECT run_id FROM contact_review WHERE kind = 'change'").fetchone()[0] == run.run_id
    assert run.patch(f"{API}/contacts/{ana['id']}", json={"email": "ana@other.org", "phone": "+41 79 000 00 00"}).status_code == 202
    assert changed() == [("contact", ana["id"])]  # the phone was written


# --- aliases and tombstones (ADR 0065) ----------------------------------------------------------------


SAM = {"name": "Sam Lee", "email": "sam@example.net", "company": "Example AG", "tags": []}
SAMANTHA = {"name": "Samantha Lee", "email": "samantha@example.org", "company": "Example AG", "tags": []}


def merged(app, gone: dict, into: dict, name: str | None = None, email: str | None = None) -> None:
    """`gone` merged into `into` as PR 3b's merge leaves it, made directly (no merge yet): its entries moved, the row
    deleted, its id an alias of `into` with the name and email `into` didn't take."""
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        conn.execute("UPDATE contact_entry SET contact_id = ? WHERE contact_id = ?", (into["id"], gone["id"]))
        conn.execute("DELETE FROM contact WHERE id = ?", (gone["id"],))
        conn.execute("INSERT INTO contact_alias (id, contact_id, name, email, merge_id) VALUES (?, ?, ?, ?, 1)", (gone["id"], into["id"], name, email))


def aliases(app) -> list[tuple]:
    """Every alias and tombstone: (id, contact_id, name, email, merge_id), the merges' first."""
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return [tuple(r) for r in conn.execute("SELECT id, contact_id, name, email, merge_id FROM contact_alias ORDER BY merge_id IS NULL, id")]


def test_a_deleted_contacts_id_is_never_a_contacts_again(owner, curator, app):
    """A create with the id of a contact deleted since, yours or an agent's retried one, is 409 gone, nothing written."""
    assert owner.delete(f"{UI}/contacts/01JQZ0V3K6Y8J2M4N5P6Q7R8SB").status_code == 204 and aliases(app) == []  # never a contact: no tombstone
    first = owner.post(f"{UI}/contacts", json=ANA | {"id": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}).json()
    assert owner.delete(f"{UI}/contacts/{first['id']}").status_code == 204
    for client, path in ((owner, UI), (curator, API)):
        again = client.post(f"{path}/contacts", json=ANA | {"id": first["id"]})
        assert (again.status_code, again.json()["error"]["code"]) == (409, "gone")
    assert owner.get(f"{UI}/contacts").json()["contacts"] == []
    gone = owner.get(f"{UI}/contacts/{first['id']}")
    assert (gone.status_code, gone.json()["error"]["code"]) == (404, "gone")
    assert owner.delete(f"{UI}/contacts/{first['id']}").status_code == 204  # a retried delete still succeeds
    assert aliases(app) == [(first["id"], None, None, None, None)]  # its tombstone, once, with nothing of Ana
    assert owner.get(f"{UI}/contacts/01JQZ0V3K6Y8J2M4N5P6Q7R8SA").json()["error"]["code"] == "not_found"  # never a contact's: a plain 404
    merged_away = contact(owner, **SAM)
    merged(app, merged_away, contact(owner, **SAMANTHA))
    assert owner.post(f"{UI}/contacts", json=SAM | {"id": merged_away["id"]}).json()["error"]["code"] == "gone"  # never the kept one


def test_an_old_id_answers_the_contact_kept_on_every_route_and_a_gone_one_404_gone(owner, curator, app):
    from contextlib import closing
    from loam import chat_items, db
    sam, samantha = contact(owner, **SAM), contact(owner, **SAMANTHA)
    merged(app, sam, samantha, "Sam Lee", "sam@example.net")
    old = sam["id"]
    for client, path in ((owner, UI), (curator, API)):
        assert client.get(f"{path}/contacts/{old}").json()["id"] == samantha["id"]  # its own id: it tells an agent it was merged
    mine = owner.patch(f"{UI}/contacts/{old}", json={"role": "CFO"}).json()
    assert (mine["id"], mine["role"]) == (samantha["id"], "CFO")
    added = curator.patch(f"{API}/contacts/{old}", json={"phone": "+41 79 000 00 00"})  # an addition: written on the kept one
    assert (added.status_code, added.json()["id"], added.json()["phone"]) == (200, samantha["id"], "+41 79 000 00 00")
    waits = curator.patch(f"{API}/contacts/{old}", json={"name": "Sam Lee"})  # an overwrite: held, about the kept one
    assert waits.status_code == 202 and held(owner)[0]["subject_id"] == samantha["id"]
    assert entry(curator, old, "Lunch", path=API)["contact_id"] == samantha["id"]
    assert [e["text"] for e in curator.get(f"{API}/contacts/{old}/history").json()["history"]] == ["Lunch"]
    kept = owner.get(f"{UI}/contacts/{samantha['id']}").json()["entry_count"]
    landed = moment(curator, "Sam Lee", contact_id=old)
    assert landed.status_code == 201 and owner.get(f"{UI}/contacts/{samantha['id']}").json()["entry_count"] == kept + 1  # on the kept one
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert chat_items.where(conn, "contact", old) == (True, f"#/contacts/{samantha['id']}")
        assert chat_items.snapshot(conn, "contact", old).title == "Samantha Lee"

    # A match whose candidate was merged away since: added to it, the moment lands on the kept contact.
    novak = contact(owner, email=None, tags=[])
    review = moment(curator, "Ana N.").json()["review_id"]
    merged(app, novak, samantha)
    settled = owner.post(f"{UI}/contact-reviews/{review}", json={"action": "add", "contact_id": novak["id"]}).json()
    assert settled["contact_id"] == samantha["id"]
    for _ in range(2):  # a retry, by the same old id, is the same answer: not 409 settled
        again = owner.post(f"{UI}/contact-reviews/{review}", json={"action": "add", "contact_id": novak["id"]})
        assert (again.status_code, again.json()) == (200, settled)

    # The kept contact deleted: every old id that named it is gone, and so is its own.
    owner.delete(f"{UI}/contacts/{samantha['id']}")
    for ref in (old, novak["id"], samantha["id"]):
        for answer in (owner.get(f"{UI}/contacts/{ref}"), curator.get(f"{API}/contacts/{ref}"), curator.patch(f"{API}/contacts/{ref}", json={"role": "x"}),
                       curator.get(f"{API}/contacts/{ref}/history"), curator.post(f"{API}/contacts/{ref}/history", json={"text": "x"}),
                       moment(curator, "Sam Lee", contact_id=ref, text="Another")):
            assert (answer.status_code, answer.json()["error"]["code"]) == (404, "gone"), (ref, answer.request.url)
        with closing(db.connect(app.state.settings.db_path)) as conn:
            assert chat_items.where(conn, "contact", ref) == (False, f"#/contacts/{ref}") and chat_items.snapshot(conn, "contact", ref) is None


def test_deleting_by_a_merged_away_id_is_404_merged_and_deletes_nothing(owner, app):
    sam, samantha = contact(owner, **SAM), contact(owner, **SAMANTHA)
    merged(app, sam, samantha)
    refused = owner.delete(f"{UI}/contacts/{sam['id']}")
    assert (refused.status_code, refused.json()["error"]["code"]) == (404, "merged") and "Samantha Lee" in refused.json()["error"]["message"]
    assert owner.get(f"{UI}/contacts/{samantha['id']}").status_code == 200
    assert aliases(app) == [(sam["id"], samantha["id"], None, None, 1)]


def test_deleting_a_contact_clears_the_aliases_pointing_at_it_inside_its_write_before_the_row_goes(owner, app, monkeypatch):
    """Found by `contact_id` before the delete, since the foreign key nulls it with the row: after, nothing tells which
    aliases were its. All in the delete's one write: a failure anywhere in it leaves everything as it was."""
    from contextlib import closing
    from loam import contacts, db, tags
    sam, samantha = contact(owner, **SAM), contact(owner, **SAMANTHA)
    bo, bea = contact(owner, name="Bo Rossi", email=None, tags=[]), contact(owner, name="Bea Rossi", email="bea@example.com", tags=[])
    merged(app, sam, samantha, "Sam Lee", "sam@example.net")
    merged(app, bo, bea, "Bo Rossi", None)
    before = aliases(app)

    def fail(conn):
        raise RuntimeError("in the delete's write")
    monkeypatch.setattr(tags, "drop_unused", fail)
    with closing(db.connect(app.state.settings.db_path)) as conn, pytest.raises(RuntimeError):
        contacts.delete(conn, samantha["id"])
    assert aliases(app) == before and owner.get(f"{UI}/contacts/{samantha['id']}").status_code == 200
    monkeypatch.undo()

    assert owner.delete(f"{UI}/contacts/{samantha['id']}").status_code == 204
    assert sorted(aliases(app)) == sorted([(sam["id"], None, None, None, 1),  # nothing of Samantha, and the foreign key nulled it
                                           (bo["id"], bea["id"], "Bo Rossi", None, 1),  # Bea's, untouched
                                           (samantha["id"], None, None, None, None)])  # her tombstone


def test_matching_finds_a_contact_through_its_aliases_and_close_alone_is_never_the_contact(owner, curator, app):
    """ADR 0065: an alias's email (any case) or its folded name, equal or close; the name check passes on either name;
    found more ways than one, one candidate; found only by `close`, through an alias or not, a candidate."""
    from contextlib import closing
    from loam import contacts, db
    samantha = contact(owner, **SAMANTHA)
    merged(app, contact(owner, **SAM), samantha, "Sam Lee", "sam@example.net")
    merged(app, contact(owner, name="Samantha Lee", email="sl@example.com", tags=[]), samantha, None, "sl@example.com")  # an email only
    ines = contact(owner, name="Ines Varga", email="ines@example.com", tags=[])
    merged(app, contact(owner, name="Ines V.", email="iv@example.com", tags=[]), ines, "Ines V.", "iv@example.com")
    owner.delete(f"{UI}/contacts/{ines['id']}")  # its alias's name and email cleared: it finds nothing
    contact(owner, name="Sam Leeds", email=None, tags=[])
    cases = [
        (("Sam Lee", "SAM@example.net "), ("email", ["Samantha Lee"])),  # the alias's email, any case, under its name
        (("Samantha Lee", "sam@example.net"), ("email", ["Samantha Lee"])),  # under the contact's own name
        (("Sam Lee", "samantha@example.org"), ("email", ["Samantha Lee"])),  # her own email, the alias's name
        (("S. Lee", "sl@example.com"), ("email", ["Samantha Lee"])),  # close to her names
        (("Bob Smith", "sam@example.net"), ("differs", ["Samantha Lee"])),  # the alias's email under another name
        (("Sam Lee", None), ("name", ["Samantha Lee"])),  # the alias's name
        (("Sam Lee", "sam@other.org"), ("differs", ["Samantha Lee"])),  # the alias's name, another email
        (("Sam Leed", None), ("close", ["Sam Leeds", "Samantha Lee"])),  # close to the alias's name and to another: candidates
        (("S. Lee", None), ("close", ["Samantha Lee"])),  # close to both her names: one candidate, still never the contact
        (("Ines V.", "iv@example.com"), ("none", [])),
        (("Ines Varga", None), ("none", [])),
    ]
    with closing(db.connect(app.state.settings.db_path)) as conn:
        for (name, email), want in cases:
            how, found = contacts.match(conn, name, email)
            assert (how, [r["name"] for r in found]) == want, (name, email)

    # A moment through an alias lands on the kept contact; one only close to it waits for you.
    before = owner.get(f"{UI}/contacts/{samantha['id']}").json()["entry_count"]
    landed = moment(curator, "Sam Lee", email="sam@example.net")
    assert (landed.status_code, landed.json()["matched"]) == (201, "email")
    assert owner.get(f"{UI}/contacts/{samantha['id']}").json()["entry_count"] == before + 1  # on the kept one
    asked = moment(curator, "S. Lee", text="Another")
    assert asked.status_code == 202 and [c["id"] for c in candidates(owner, asked.json()["review_id"])] == [samantha["id"]]


def test_an_alias_email_never_makes_a_sender_known(owner, app):
    """inbound._known reads contacts' own emails only (ADR 0065): an address merged away needn't keep the trust."""
    from contextlib import closing
    from loam import db, inbound
    merged(app, contact(owner, **SAM), contact(owner, **SAMANTHA), "Sam Lee", "sam@example.net")
    with closing(db.connect(app.state.settings.db_path)) as conn:
        known = inbound._known(conn, "email")
    assert inbound.label("samantha@example.org", False, frozenset(), known) == "known"
    assert inbound.label("sam@example.net", False, frozenset(), known) == "unknown"


def test_a_moment_you_settled_asked_again_after_its_contact_was_merged_answers_the_contact_kept(owner, curator, app):
    """_decided resolves the contact the moment landed on: merged away since, it's the contact kept, with the entry that
    moved there; not asked again as if the contact were gone."""
    novak, samantha = contact(owner, email=None, tags=[]), contact(owner, **SAMANTHA)
    review = moment(curator, "Ana N.").json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{review}", json={"action": "add", "contact_id": novak["id"]})
    entry_id = owner.get(f"{UI}/contacts/{novak['id']}/history").json()["history"][0]["id"]
    merged(app, novak, samantha)
    again = moment(curator, "Ana N.")
    assert again.status_code == 200, again.text
    assert (again.json()["matched"], again.json()["added"]) == ("owner", False)
    assert entry_id in [e["id"] for e in history(owner, samantha["id"], UI)]  # it landed on the contact kept
