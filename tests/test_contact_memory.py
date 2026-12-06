"""Your contact decisions feed memory (ADR 0065 §5, loam.contact_memory): the templates, what reaches the
shared view and what never does, the switches, the job's post into `contact-decisions`, and removal when a merge is
undone or a contact deleted. Against tests/fake_honcho.py, never a real Honcho. Every name here is made up."""

import json
from contextlib import closing

from test_contact_merge import view_merge
from test_contacts import API, UI, agent, contact, curator, moment, today  # noqa: F401  (agent, curator, today: fixtures)
from test_memory import mem, remote, settings_of  # noqa: F401  (fixtures)
from loam import contact_memory, db, memory

MEETING = '{"id":"00000001","kind":"meeting"}'
SECRET = "zzmarkerzz"  # where it must never land: every field the templates may not take holds it


def made(**more) -> dict:
    return {"name": "Ana N.", "source": MEETING, "day": "2026-11-12"} | more


def rows(app) -> list[dict]:
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM memory_conclusion ORDER BY id")]


def posted(remote) -> list[dict]:
    return [c for c in remote.conclusions if c.get("session_id") == contact_memory.SESSION]


def job(app, mem) -> None:
    memory.work(app.state.integrations, mem)


# --- the templates ----------------------------------------------------------------------------------------------------


def test_each_template_says_only_names_a_company_the_sources_kind_and_day_and_your_note():
    ana = {"name": "Ana Novak", "company": "Example AG"}
    assert contact_memory.added(made(), ana) == "“Ana N.” in a meeting on 2026-11-12 is the contact Ana Novak at Example AG."
    assert contact_memory.added(made(source='{"id":"01J","kind":"goal"}'), {"name": "Ana Novak", "company": None}) == \
        "“Ana N.” in a task on 2026-11-12 is the contact Ana Novak."
    assert contact_memory.created(made(), [ana]) == "“Ana N.” in a meeting on 2026-11-12 is not Ana Novak at Example AG: a contact of their own."
    many = [{"name": f"Ana {c}", "company": None} for c in "ABCDE"]
    assert contact_memory.created(made(), many) == \
        "“Ana N.” in a meeting on 2026-11-12 is not Ana A or Ana B or Ana C or 2 others: a contact of their own."
    assert contact_memory.created(made(), []) == "“Ana N.” in a meeting on 2026-11-12 is a contact of their own."
    assert contact_memory.merged("Sam Lee", "Samantha Lee", "Example AG") == "Sam Lee is the same person as Samantha Lee at Example AG."
    assert contact_memory.ignored(made(), "A neighbour") == "About “Ana N.” in a meeting on 2026-11-12: A neighbour"
    assert contact_memory.dismissed("Ana Novak", ["email", "company"], "Kept her work address") == \
        "About a change to Ana Novak's email and company: Kept her work address"
    assert contact_memory.not_same("Bea Rossi", "Bo Rossi", "Brothers") == "About Bea Rossi and Bo Rossi: Brothers"
    long = contact_memory.merged("x" * 300, "y" * 300, "z" * 300)
    assert long == f"{'x' * 99}… is the same person as {'y' * 99}… at {'z' * 99}…."  # each value at most 100
    assert len(contact_memory.created(made(name="n" * 300), [{"name": "m" * 300, "company": "c" * 300}] * 3)) <= contact_memory.TEXT_MAX


# --- what's kept, and never ---------------------------------------------------------------------------------------------


def test_what_each_decision_teaches_and_nothing_else_reaches_memory(owner, curator, remote, mem, app):
    """Added, created, merged, and with a note ignored, dismissed and not the same: a conclusion each. The other fields
    hold SECRET, and no conclusion, kept or posted, has it: no email, phone, role, tags, context, text or reason."""
    hidden = {"email": f"{SECRET}@example.org", "phone": "+41 79 000 00 00", "role": SECRET, "context_md": SECRET, "tags": [SECRET]}
    ana = contact(owner, name="Ana Novak", company="Example AG", **hidden)
    contact(owner, name="Ana Petrović", company=None, **hidden | {"email": f"p{SECRET}@example.org"})
    asked = [moment(curator, "Ana", text=f"{SECRET} {i}", email=None).json()["review_id"] for i in range(3)]
    owner.post(f"{UI}/contact-reviews/{asked[0]}", json={"action": "add", "contact_id": ana["id"]})
    owner.post(f"{UI}/contact-reviews/{asked[1]}", json={"action": "create"})
    owner.post(f"{UI}/contact-reviews/{asked[2]}", json={"action": "ignore", "note": "A neighbour"})
    held = curator.patch(f"{API}/contacts/{ana['id']}", json={"role": f"CEO {SECRET}", "phone": None}).json()["held"]["review_id"]  # the marker in an after-value
    owner.post(f"{UI}/contact-reviews/{held}", json={"action": "dismiss", "note": "Kept as is"})
    bea = contact(owner, name="Bea Rossi", company=None, **hidden | {"email": None})
    bo = contact(owner, name="Bo Rossi", company=None, **hidden | {"email": None})
    s = curator.post(f"{API}/contacts/{bea['id']}/merge-suggestions", json={"other_id": bo["id"], "reason": SECRET}).json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{s}", json={"action": "dismiss", "note": "Brothers"})
    sam, samantha = contact(owner, name="Sam Lee", company=None, **hidden | {"email": None}), contact(owner, name="Samantha Lee", company=None,
                                                                                                    **hidden | {"email": None})
    merge_id = view_merge(owner, samantha, sam)["merge_id"]

    kept = rows(app)
    assert [r["ref"] for r in kept] == [f"contact-review:{asked[0]}", f"contact-review:{asked[1]}", f"contact-review:{asked[2]}",
                                        f"contact-review:{held}", f"contact-review:{s}", f"contact-merge:{merge_id}"]
    assert [r["text"] for r in kept] == [
        "“Ana” in a note on 2026-10-22 is the contact Ana Novak at Example AG.",
        "“Ana” in a note on 2026-10-22 is not Ana Novak at Example AG or Ana Petrović: a contact of their own.",
        "About “Ana” in a note on 2026-10-22: A neighbour",
        "About a change to Ana Novak's phone and role: Kept as is",
        "About Bea Rossi and Bo Rossi: Brothers",
        "Sam Lee is the same person as Samantha Lee."]
    assert json.loads(kept[0]["contact_ids"])[0] == ana["id"] and set(json.loads(kept[-1]["contact_ids"])) == {sam["id"], samantha["id"]}
    job(app, mem)
    assert len(posted(remote)) == 6 and all(r["text"] is None and r["honcho_id"] for r in rows(app))  # the text cleared once Honcho has it
    assert {(c["observer_id"], c["observed_id"]) for c in posted(remote)} == {("owner", "owner")}  # your view of yourself
    everything = json.dumps([*rows(app), *posted(remote)], ensure_ascii=False)
    assert SECRET not in everything and "+41" not in everything and "@example.org" not in everything


def test_nothing_for_an_applied_change_a_pass_without_a_note_or_a_stale_one(owner, curator, remote, mem, app):
    ana = contact(owner, name="Ana Novak", company=None, email=None, tags=[])
    contact(owner, name="Ana Petrović", company=None, email=None, tags=[])
    ignored = moment(curator, "Ana", email=None).json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{ignored}", json={"action": "ignore"})
    applied = curator.patch(f"{API}/contacts/{ana['id']}", json={"name": "Ana Novak-Ruiz"}).json()["held"]["review_id"]
    owner.post(f"{UI}/contact-reviews/{applied}", json={"action": "apply"})
    stale = curator.patch(f"{API}/contacts/{ana['id']}", json={"name": "Ana Ruiz"}).json()["held"]["review_id"]
    owner.patch(f"{UI}/contacts/{ana['id']}", json={"name": "Ana R."})
    assert owner.post(f"{UI}/contact-reviews/{stale}", json={"action": "apply"}).status_code == 409
    dismissed = curator.patch(f"{API}/contacts/{ana['id']}", json={"name": "Ana"}).json()["held"]["review_id"]
    owner.post(f"{UI}/contact-reviews/{dismissed}", json={"action": "dismiss"})
    assert rows(app) == []


def test_kept_only_while_memory_and_your_words_are_on_and_posted_only_while_your_words_are(owner, curator, remote, mem, app):
    ana = contact(owner, name="Ana Novak", company=None, email=None, tags=[])
    contact(owner, name="Ana Petrović", company=None, email=None, tags=[])
    first, second, third = (moment(curator, "Ana", text=t, email=None).json()["review_id"] for t in ("one", "two", "three"))
    settings_of(owner, mem, send_words=False)
    owner.post(f"{UI}/contact-reviews/{first}", json={"action": "add", "contact_id": ana["id"]})
    assert rows(app) == []  # judged when you settle: nothing, then or later
    settings_of(owner, mem, send_words=True)
    owner.post(f"{UI}/contact-reviews/{second}", json={"action": "add", "contact_id": ana["id"]})
    settings_of(owner, mem, send_words=False)  # switched off before the job: it waits
    job(app, mem)
    assert posted(remote) == [] and rows(app)[0]["honcho_id"] is None
    settings_of(owner, mem, send_words=True)
    job(app, mem)
    assert [c["content"] for c in posted(remote)] == ["“Ana” in a note on 2026-10-22 is the contact Ana Novak."]
    assert owner.patch(f"/ui/api/integrations/{mem}", json={"enabled": False}).status_code == 200  # memory off
    owner.post(f"{UI}/contact-reviews/{third}", json={"action": "add", "contact_id": ana["id"]})
    assert len(rows(app)) == 1


def test_undoing_the_merge_or_deleting_a_contact_removes_what_it_taught_waiting_or_posted(owner, remote, mem, app):
    """Waiting: never posted. Posted: the job deletes it, a 404 counting as gone. A contact's deletion reaches its
    aliases' too."""
    sam, samantha = (contact(owner, name=n, company=None, email=None, tags=[]) for n in ("Sam Lee", "Samantha Lee"))
    waiting = view_merge(owner, samantha, sam)["merge_id"]
    owner.post(f"{UI}/contact-merges/{waiting}/undo")
    job(app, mem)
    assert posted(remote) == [] and rows(app)[0]["remove"] == 1 and rows(app)[0]["removed_at"] is not None

    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    assert len(posted(remote)) == 1
    owner.post(f"{UI}/contact-merges/{done}/undo")
    job(app, mem)
    assert posted(remote) == [] and rows(app)[1]["removed_at"] is not None

    # A contact deleted: by its own id or an alias's, landed or merged; Honcho's 404 (deleted on About you) is gone.
    bea, bo = (contact(owner, name=n, company=None, email=None, tags=[]) for n in ("Bea Rossi", "Bo Rossi"))
    view_merge(owner, bea, bo)
    job(app, mem)
    [c] = posted(remote)
    remote.conclusions.remove(c)  # deleted in Honcho meanwhile
    assert owner.delete(f"{UI}/contacts/{bea['id']}").status_code == 204
    job(app, mem)
    assert rows(app)[-1]["remove"] == 1 and rows(app)[-1]["removed_at"] is not None


def test_an_unrestricted_agent_never_recalls_your_decisions(owner, remote, mem, app, agent):
    """The shared view is read only by agents that read your profile (restricted by their access, not isolated)."""
    sam, samantha = (contact(owner, name=n, company=None, email=None, tags=[]) for n in ("Sam Lee", "Samantha Lee"))
    view_merge(owner, samantha, sam)
    job(app, mem)
    plain = agent("plain", "write")
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert not memory.shared(conn, plain.id)
    found = plain.get(f"{API}/memory", params={"query": "Sam Lee same person"}).json()
    assert "Sam Lee" not in json.dumps(found)


def test_whether_honcho_concludes_from_your_words_leaves_your_decisions_out(owner, remote, mem, app):
    """Their conclusions cite nothing, by design: `_derived_yet` asks Honcho for the shared view without their session."""
    from loam import memory as m
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        conn.execute("INSERT INTO memory_message (ref, session, source, level, created_at, kept_at, honcho_id) VALUES"
                     " ('r', 'goal-x', 'comment', 0, ?, ?, 'h1')", (m._iso(), m._iso()))
    sam, samantha = (contact(owner, name=n, company=None, email=None, tags=[]) for n in ("Sam Lee", "Samantha Lee"))
    view_merge(owner, samantha, sam)
    job(app, mem)
    lists = [b for meth, p, b in remote.requests if meth == "POST" and "/conclusions/list" in p]
    assert any(b["filters"].get("session_id") == {"ne": contact_memory.SESSION} for b in lists)


# --- the review's: removal that can't be lost, what the dream derived, and the switches the job itself reads -----------


def merged_pair(owner, *names: str) -> tuple[dict, dict]:
    return tuple(contact(owner, name=n, company=None, email=None, tags=[]) for n in names)


def test_one_removed_while_honcho_takes_it_keeps_its_id_and_is_deleted_once_honcho_answers(owner, remote, mem, app, monkeypatch):
    """The race: the contact is deleted while the job posts its conclusion, and Honcho goes down before it's deleted. The
    id Honcho gave is kept, so a later job deletes it: never a conclusion left in Honcho for good."""
    from test_integrations import sync
    from loam import contacts
    from loam.integrations import honcho
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    view_merge(owner, samantha, sam)
    real = honcho.Honcho.conclude

    def meanwhile(self, ctx, session, text):
        made_ = real(self, ctx, session, text)
        with closing(db.connect(app.state.settings.db_path)) as conn:
            contacts.delete(conn, samantha["id"])
        remote.down()
        return made_
    monkeypatch.setattr(honcho.Honcho, "conclude", meanwhile)
    job(app, mem)
    [row] = rows(app)
    assert (row["remove"], row["removed_at"], row["honcho_id"] is not None) == (1, None, True)  # kept, to delete
    assert len(posted(remote)) == 1
    monkeypatch.setattr(honcho.Honcho, "conclude", real)  # not undo(): the fake's own patches are monkeypatch's too
    remote.up()
    sync(app, mem)
    job(app, mem)
    assert posted(remote) == [] and rows(app)[0]["removed_at"] is not None


def test_a_removal_takes_what_the_dream_derived_from_it_too(owner, remote, mem, app):
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    [c] = posted(remote)
    derived = remote.conclude("owner", "Sam and Samantha are one person", level="deductive", sources=[c["id"]])
    remote.conclude("owner", "One person, one contact", level="inductive", sources=[derived["id"]])
    remote.conclude("owner", "Plays the cello")  # not derived from it: stays
    owner.post(f"{UI}/contact-merges/{done}/undo")
    job(app, mem)
    assert [x["content"] for x in remote.conclusions if x["observer_id"] == "owner"] == ["Plays the cello"]


def test_a_contact_deleted_takes_the_conclusions_naming_a_contact_merged_into_it(owner, curator, remote, mem, app):
    """A match added to Ana, Ana merged into Cleo, Cleo deleted: Ana's conclusion goes (by her alias)."""
    ana = contact(owner, name="Ana Novak", company=None, email=None, tags=[])
    contact(owner, name="Ana Petrović", company=None, email=None, tags=[])
    asked = moment(curator, "Ana", email=None).json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{asked}", json={"action": "add", "contact_id": ana["id"]})
    cleo = contact(owner, name="Cleo Varga", company=None, email=None, tags=[])
    view_merge(owner, cleo, ana)
    job(app, mem)
    assert len(posted(remote)) == 2
    owner.delete(f"{UI}/contacts/{cleo['id']}")
    job(app, mem)
    assert posted(remote) == [] and all(r["removed_at"] for r in rows(app))


def test_the_job_posts_none_while_your_words_are_off_even_with_other_work(owner, remote, mem, app):
    """Send my words off after one was kept: a removal gives the job work, and it posts nothing of what waits."""
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    bea, bo = merged_pair(owner, "Bea Rossi", "Bo Rossi")
    view_merge(owner, bea, bo)  # waits
    settings_of(owner, mem, send_words=False)
    owner.post(f"{UI}/contact-merges/{done}/undo")
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert memory.due(conn) == [mem]  # the removal
    job(app, mem)
    assert posted(remote) == [] and rows(app)[1]["honcho_id"] is None


def test_the_purge_drops_one_waiting_a_week_and_says_so(owner, remote, mem, app):
    from datetime import UTC, datetime, timedelta
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    view_merge(owner, samantha, sam)
    with closing(db.connect(app.state.settings.db_path)) as conn:
        memory.purge(conn, datetime.now(UTC) + memory.KEEP + timedelta(minutes=1))
    [row] = rows(app)
    assert (row["remove"], row["removed_at"] is not None, row["text"], row["honcho_id"]) == (1, True, None, None)
    said = owner.get(f"/ui/api/integrations/{mem}").json()["log"][0]["message"]
    assert said == "1 of your contact decisions not sent to Honcho within 7 days dropped"
    job(app, mem)
    assert posted(remote) == []


def test_a_delete_honcho_fails_is_tried_again(owner, remote, mem, app):
    from test_integrations import sync
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    owner.post(f"{UI}/contact-merges/{done}/undo")
    remote.server_error()
    job(app, mem)
    detail = owner.get(f"/ui/api/integrations/{mem}").json()
    assert detail["health"] == "failing" and "1 contact decision waits to be deleted" in detail["log"][0]["message"]
    assert len(posted(remote)) == 1 and rows(app)[0]["removed_at"] is None
    remote.up()
    sync(app, mem)
    job(app, mem)
    assert posted(remote) == [] and rows(app)[0]["removed_at"] is not None


def test_your_note_keeps_its_300_and_an_agents_quotes_never_close_loams():
    assert contact_memory.ignored(made(name='Ana “the” "N."'), "x" * 300).startswith("About “Ana the N.” in a meeting")
    assert contact_memory.ignored(made(), "x" * 300).endswith("x" * 300)
    assert contact_memory.not_same("Bea", "Bo", "y" * 400).endswith("y" * 299 + "…")


def test_a_failure_part_way_through_a_removal_leaves_nothing_unreachable(owner, remote, mem, app, monkeypatch):
    """The review's probe: R, D derived from it, I from D; the second delete fails once. A later job, Honcho back,
    leaves nothing of yours from it: the tree is listed whole first, and deleted leaves first, R last."""
    from test_integrations import sync
    from loam.integrations import honcho
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    [r] = posted(remote)
    d = remote.conclude("owner", "Derived from it", level="deductive", sources=[r["id"]])
    remote.conclude("owner", "Derived from that", level="inductive", sources=[d["id"]])
    real, calls = honcho.Honcho.forget, []

    def flaky(self, ctx, conclusion_id):
        calls.append(conclusion_id)
        if len(calls) == 2:
            remote.server_error()
        return real(self, ctx, conclusion_id)
    monkeypatch.setattr(honcho.Honcho, "forget", flaky)
    owner.post(f"{UI}/contact-merges/{done}/undo")
    job(app, mem)
    assert rows(app)[0]["removed_at"] is None  # not done: tried again
    remote.up()
    sync(app, mem)
    job(app, mem)
    assert [c for c in remote.conclusions if c["observer_id"] == "owner"] == [] and rows(app)[0]["removed_at"] is not None


def test_a_removal_never_deletes_an_agents_own_memory_whatever_honcho_answers(owner, remote, mem, app, agent):
    """A server that ignored the filter (`leak`: every pair's conclusions): only the shared view's are deleted."""
    worker = agent("keeper", "write")
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    remote.conclude(f"agent-{worker.id}", "The owner likes tea")
    remote.leak = True
    owner.post(f"{UI}/contact-merges/{done}/undo")
    job(app, mem)
    remote.leak = False
    assert [c["content"] for c in remote.conclusions] == ["The owner likes tea"]


def test_a_removal_deletes_at_most_a_jobs_worth_and_the_next_carries_on(owner, remote, mem, app, monkeypatch):
    sam, samantha = merged_pair(owner, "Sam Lee", "Samantha Lee")
    done = view_merge(owner, samantha, sam)["merge_id"]
    job(app, mem)
    [r] = posted(remote)
    for i in range(3):
        remote.conclude("owner", f"Derived {i}", level="deductive", sources=[r["id"]])
    monkeypatch.setattr(memory, "RUN_SENDS", 2)
    owner.post(f"{UI}/contact-merges/{done}/undo")
    job(app, mem)
    assert len([c for c in remote.conclusions if c["observer_id"] == "owner"]) == 2 and rows(app)[0]["removed_at"] is None
    job(app, mem)
    assert [c for c in remote.conclusions if c["observer_id"] == "owner"] == [] and rows(app)[0]["removed_at"] is not None
