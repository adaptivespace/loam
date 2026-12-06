"""Merging two contacts, undoing a merge, and suggested merges (ADR 0065 §1, §3, §4; PRs 3b, 4 and 5): the merge
view's defaults, what a merge moves and settles, its audit and undo, loam's duplicate check and an agent's
suggestions. Every name, address and number here is made up. The contacts' own helpers and fixtures are
test_contacts.py's."""

from datetime import date

import pytest

from conftest import cleared
from test_contacts import API, SAM, SAMANTHA, UI, agent, aliases, contact, curator, entry, held, merged, moment, today  # noqa: F401 (agent, curator and today are fixtures)


# --- merging two contacts (ADR 0065) -------------------------------------------------------------------------


DETAILS = ("name", "email", "phone", "company", "role")  # what a merge takes from either side


def stamp(app, c: dict, created: str, modified: str) -> dict:
    """A contact's created_at and modified_at set, so which is older and which changed last doesn't hang on a millisecond."""
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        conn.execute("UPDATE contact SET created_at = ?, modified_at = ? WHERE id = ?", (created, modified, c["id"]))
    return c | {"created_at": created, "modified_at": modified}


def pair(owner, app) -> tuple[dict, dict]:
    """Sam Lee, made first, and Samantha Lee, changed last: the ADR's example."""
    sam = contact(owner, **(SAM | {"phone": "+41 79 000 00 01", "role": None, "context_md": "Met at the offsite.", "tags": ["work", "#Finance"]}))
    samantha = contact(owner, **(SAMANTHA | {"phone": None, "role": "CFO", "context_md": "Prefers email.", "tags": ["work", "personal"]}))
    return (stamp(app, sam, "2026-10-01T09:00:00.000Z", "2026-10-02T09:00:00.000Z"),
            stamp(app, samantha, "2026-10-05T09:00:00.000Z", "2026-10-06T09:00:00.000Z"))


def merge(owner, kept: dict, gone: dict, **body):
    """POST the merge as the view would, `gone` into `kept`, with the view's defaults unless `body` says otherwise."""
    view = owner.get(f"{UI}/contacts/{kept['id']}/merge", params={"other": gone["id"]}).json()
    sent = {"other_id": gone["id"], "keep": kept["id"], "fields": view["fields"], "context_md": view["context_md"],
            "seen": {c["id"]: c["modified_at"] for c in view["contacts"]}} | body
    return owner.post(f"{UI}/contacts/{kept['id']}/merge", json=sent)


def merges(app) -> list[dict]:
    import json
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return [{k: json.loads(r[k]) if k.endswith("_json") and r[k] else r[k] for k in r.keys()}
                for r in conn.execute("SELECT * FROM contact_merge ORDER BY id")]


def test_the_merge_view_shows_both_contacts_each_details_default_the_joined_context_and_what_waits(owner, curator, app):
    sam, samantha = pair(owner, app)
    waits = curator.patch(f"{API}/contacts/{sam['id']}", json={"name": "Samuel Lee"}).json()["held"]["review_id"]
    sam = owner.get(f"{UI}/contacts/{sam['id']}").json()
    view = owner.get(f"{UI}/contacts/{samantha['id']}/merge", params={"other": sam["id"]}).json()
    assert [c["name"] for c in view["contacts"]] == ["Samantha Lee", "Sam Lee"] and view["contacts"][0]["entry_count"] == 0
    assert view["keep"] == sam["id"]  # the older: its id sits in the most links
    assert view["fields"] == {"name": samantha["id"], "email": samantha["id"], "phone": sam["id"],  # an empty value never wins
                              "company": samantha["id"], "role": samantha["id"]}
    assert view["context_md"] == "Prefers email.\n\nMet at the offsite." and view["too_long"] is False  # the newer first
    assert view["decisions"] == [{"id": waits, "kind": "change"}]

    from loam import contact_merge
    row = lambda text, at: {"context_md": text, "modified_at": at, "id": at}  # noqa: E731
    assert contact_merge.joined(row("Same.", "2"), row(" Same. ", "1")) == "Same."  # the same twice: once
    assert contact_merge.joined(row("", "2"), row("Only.\n", "1")) == "Only.\n"  # one empty: the other as it is
    assert contact_merge.joined(row("", "2"), row(" ", "1")) == ""
    assert contact_merge.joined(row("Notes:  \n", "2"), row("\n    code\n", "1")) == "Notes:  \n\n    code"  # only blank lines trimmed
    big = contact_merge.joined(row("é" * 10_000, "2"), row("é" * 6_000, "1"))
    assert contact_merge._too_long(big) and not contact_merge._too_long("é" * 15_000)

    assert owner.get(f"{UI}/contacts/{sam['id']}/merge", params={"other": sam["id"]}).json()["error"]["code"] == "same_contact"
    assert curator.get(f"{API}/contacts/{sam['id']}/merge", params={"other": samantha["id"]}).status_code == 404  # yours alone


def test_a_merge_moves_the_history_and_tags_takes_the_details_you_chose_and_leaves_an_alias(owner, app):
    sam, samantha = pair(owner, app)
    lunch, call = entry(owner, sam["id"], "Lunch in Bern"), entry(owner, samantha["id"], "Call about Q4")
    done = merge(owner, samantha, sam, fields={"name": samantha["id"], "email": samantha["id"], "phone": sam["id"],
                                                "company": samantha["id"], "role": samantha["id"]})
    assert done.status_code == 200, done.text
    kept = done.json()["contact"]
    assert {k: kept[k] for k in ("id", "name", "email", "phone", "company", "role", "context_md", "entry_count", "modified_by")} == {
        "id": samantha["id"], "name": "Samantha Lee", "email": "samantha@example.org", "phone": "+41 79 000 00 01", "company": "Example AG",
        "role": "CFO", "context_md": "Prefers email.\n\nMet at the offsite.", "entry_count": 2, "modified_by": "me"}
    assert sorted(kept["tags"]) == ["Finance", "personal", "work"] and kept["created_at"] == samantha["created_at"]
    assert {e["id"] for e in owner.get(f"{UI}/contacts/{samantha['id']}/history").json()["history"]} == {lunch["id"], call["id"]}
    assert owner.get(f"{UI}/contacts/{sam['id']}").json()["id"] == samantha["id"]  # the old id answers the kept one
    assert aliases(app) == [(sam["id"], samantha["id"], "Sam Lee", "sam@example.net", done.json()["merge_id"])]  # the name and email it lost

    [audit] = merges(app)
    assert (audit["id"], audit["kept_id"], audit["removed_id"], audit["review_id"]) == (done.json()["merge_id"], samantha["id"], sam["id"], None)
    assert audit["fields_json"] == {"name": samantha["id"], "email": samantha["id"], "phone": sam["id"], "company": samantha["id"],
                                    "role": samantha["id"], "context_md": "joined"}
    finance = next(t["id"] for t in owner.get(f"{UI}/tags").json()["tags"] if t["key"] == "finance")
    assert audit["moved_json"] == {"entries": [lunch["id"]], "tags": [finance], "stale": [], "merged": [], "candidates": {}, "aliases": []}
    assert audit["snapshot_json"].pop("written") == {"context_md": "Prefers email.\n\nMet at the offsite."}  # what the merge wrote
    assert {i: (c["name"], c["phone"], sorted(c["tags"])) for i, c in audit["snapshot_json"].items()} == {
        sam["id"]: ("Sam Lee", "+41 79 000 00 01", ["Finance", "work"]), samantha["id"]: ("Samantha Lee", None, ["personal", "work"])}


def test_the_alias_keeps_the_name_and_email_the_kept_contact_didnt_take_from_either_side(owner, app):
    """Keeping Sam's email stores Samantha's; the same name, or an empty side, stores none."""
    sam, samantha = pair(owner, app)
    edited = merge(owner, samantha, sam, context_md="Edited in the view.",
                   fields={"name": samantha["id"], "email": sam["id"], "phone": sam["id"], "company": samantha["id"], "role": sam["id"]})
    assert edited.json()["contact"]["email"] == "sam@example.net" and edited.json()["contact"]["role"] is None  # you may choose empty
    assert aliases(app) == [(sam["id"], samantha["id"], "Sam Lee", "samantha@example.org", edited.json()["merge_id"])]
    assert merges(app)[0]["fields_json"]["context_md"] == "edited"
    ana, twin = contact(owner, email=None, tags=[]), contact(owner, name="ana novák", email="ana@example.org", tags=[])
    merged_ = merge(owner, ana, twin, fields=dict.fromkeys(DETAILS, ana["id"]))  # Ana's empty email chosen over the twin's
    assert merged_.json()["contact"]["email"] is None
    assert aliases(app)[1] == (twin["id"], ana["id"], None, "ana@example.org", merged_.json()["merge_id"])  # the same name folded
    from contextlib import closing
    from loam import contacts, db
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert [r["id"] for r in contacts.match(conn, "Ana Novak", "ana@example.org")[1]] == [ana["id"]]  # still found by it
    bea, bo = contact(owner, name="Bea Rossi", email=None, tags=[]), contact(owner, name="Bo Rossi", email=None, tags=[])
    none_lost = merge(owner, bea, bo, fields=dict.fromkeys(DETAILS, bo["id"]))
    assert aliases(app)[2] == (bo["id"], bea["id"], "Bea Rossi", None, none_lost.json()["merge_id"])  # no email on either side


def test_a_merge_points_the_aliases_of_the_one_merged_away_at_the_kept_one_before_it_goes(owner, app):
    """One hop: A merged into B, then B into C, leaves A and B both aliases of C; none nulled by the foreign key."""
    a = contact(owner, name="Ana Novak", email="a@example.org", tags=[])
    b = contact(owner, name="Ana Novak", email="b@example.org", tags=[])
    c = contact(owner, name="Ana Novak", email="c@example.org", tags=[])
    first = merge(owner, b, a, fields=dict.fromkeys(DETAILS, b["id"])).json()["merge_id"]
    second = merge(owner, c, b, fields=dict.fromkeys(DETAILS, c["id"])).json()["merge_id"]
    assert sorted(aliases(app)) == sorted([(a["id"], c["id"], None, "a@example.org", first), (b["id"], c["id"], None, "b@example.org", second)])
    assert merges(app)[1]["moved_json"]["aliases"] == [a["id"]]
    assert owner.get(f"{UI}/contacts/{a['id']}").json()["id"] == c["id"]


def test_a_merge_settles_the_decisions_naming_the_one_merged_away_and_points_matches_at_the_kept_one(owner, curator, app):
    import json
    from contextlib import closing
    from loam import db
    sam, samantha = pair(owner, app)
    bea = contact(owner, name="Bea Rossi", email="bea@example.com", tags=[])
    on_sam = curator.patch(f"{API}/contacts/{sam['id']}", json={"name": "Samuel Lee"}).json()["held"]["review_id"]
    on_samantha = curator.patch(f"{API}/contacts/{samantha['id']}", json={"role": "CEO"}).json()["held"]["review_id"]
    both = moment(curator, "S. Lee").json()["review_id"]  # candidates: Sam and Samantha
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        def suggest(x: dict, y: dict) -> int:
            low, high = sorted((x["id"], y["id"]))
            return conn.execute("INSERT INTO contact_review (kind, subject_id, other_id, rule, created_at) VALUES ('merge', ?, ?, 'name', 'x')",
                                (low, high)).lastrowid
        ours, sam_bea, samantha_bea = suggest(sam, samantha), suggest(sam, bea), suggest(samantha, bea)
        with_bea = conn.execute("INSERT INTO contact_review (kind, moment_json, candidates_json, author_id, created_at) VALUES ('match', ?, ?, ?, 'x')",
                                (json.dumps({"name": "x"}), json.dumps([sam["id"], bea["id"]]), curator.id)).lastrowid
    sam = owner.get(f"{UI}/contacts/{sam['id']}").json()
    other_pair = merge(owner, samantha, sam, review_id=samantha_bea)
    assert (other_pair.status_code, other_pair.json()["error"]["code"]) == (422, "invalid")  # another pair's suggestion
    done = merge(owner, samantha, sam, review_id=ours)
    assert done.status_code == 200, done.text

    with closing(db.connect(app.state.settings.db_path)) as conn:
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM contact_review")}
    assert {i: rows[i]["outcome"] for i in (on_sam, on_samantha, ours, sam_bea, samantha_bea)} == {
        on_sam: "stale", on_samantha: None, ours: "merged", sam_bea: "stale", samantha_bea: None}
    assert rows[ours]["contact_id"] == samantha["id"]
    assert json.loads(rows[both]["candidates_json"]) == [samantha["id"]]  # deduped
    assert json.loads(rows[with_bea]["candidates_json"]) == [samantha["id"], bea["id"]]
    audit = merges(app)[0]
    assert audit["review_id"] == ours and audit["moved_json"]["merged"] == [ours] and sorted(audit["moved_json"]["stale"]) == sorted([on_sam, sam_bea])
    assert audit["moved_json"]["candidates"] == {str(both): [sam["id"], samantha["id"]], str(with_bea): [sam["id"], bea["id"]]}
    from loam import agents, contacts
    with closing(db.connect(app.state.settings.db_path)) as conn:
        shown = contacts.review_json(conn, rows[both], agents.names(conn))
    assert [c["id"] for c in shown["candidates"]] == [samantha["id"]]


def test_a_settled_decision_shows_a_contact_merged_since_as_the_kept_one(owner, curator, app):
    """Settled decisions stay as they were (ADR 0065), and resolve through the alias as they're shown."""
    sam, samantha = pair(owner, app)
    held_change = curator.patch(f"{API}/contacts/{samantha['id']}", json={"role": "CEO"}).json()["held"]["review_id"]
    owner.post(f"{UI}/contact-reviews/{held_change}", json={"action": "dismiss"})
    ignored = moment(curator, "S. Lee").json()["review_id"]
    owner.post(f"{UI}/contact-reviews/{ignored}", json={"action": "ignore"})
    keep = owner.get(f"{UI}/contacts/{sam['id']}").json()
    merge(owner, keep, owner.get(f"{UI}/contacts/{samantha['id']}").json())
    settled = {r["id"]: r for r in owner.get(f"{UI}/contact-reviews", params={"state": "settled"}).json()["reviews"]}
    assert [c["id"] for c in settled[ignored]["candidates"]] == [sam["id"]]  # both were candidates; one contact now
    assert settled[held_change]["contact"] == {"id": sam["id"], "name": "Samantha Lee"}


def test_a_merge_is_only_of_what_you_saw(owner, curator, app):
    sam, samantha = pair(owner, app)
    view = owner.get(f"{UI}/contacts/{samantha['id']}/merge", params={"other": sam["id"]}).json()
    curator.patch(f"{API}/contacts/{sam['id']}", json={"role": "Designer"})  # an addition: written, so Sam changed since
    changed = merge(owner, samantha, sam, seen={c["id"]: c["modified_at"] for c in view["contacts"]})
    assert changed.status_code == 412 and changed.json()["error"]["code"] == "changed"
    assert {c["id"]: c["role"] for c in changed.json()["contacts"]} == {samantha["id"]: "CFO", sam["id"]: "Designer"}  # as they are now
    fields = view["fields"]
    for bad, code in (({"context_md": "x" * 20_001}, "too_long"), ({"context_md": "€" * 10_001}, "too_long"),
                      ({"keep": contact(owner, name="Bea Rossi", email=None, tags=[])["id"]}, "invalid"),
                      ({"fields": {k: v for k, v in fields.items() if k != "role"}}, "invalid"),
                      ({"fields": fields | {"role": "01JQZ0V3K6Y8J2M4N5P6Q7R8S9"}}, "invalid"), ({"seen": {sam["id"]: "x"}}, "invalid"),
                      ({"review_id": 999}, "invalid")):
        refused = merge(owner, samantha, sam, **bad)
        assert (refused.status_code, refused.json()["error"]["code"]) == (422, code), bad

    ana = contact(owner, email=None, tags=[])
    merged(app, ana, samantha)  # Ana's id: an alias of Samantha's
    for other in (ana, {"id": "01JQZ0V3K6Y8J2M4N5P6Q7R8SC"}):
        sent = {"other_id": other["id"], "keep": samantha["id"], "fields": {f: samantha["id"] for f in fields}, "context_md": "",
                "seen": {samantha["id"]: "x", other["id"]: "x"}}
        refused = owner.post(f"{UI}/contacts/{samantha['id']}/merge", json=sent)
        assert refused.status_code == 404, refused.text
        assert owner.get(f"{UI}/contacts/{other['id']}/merge", params={"other": samantha["id"]}).status_code == 404
    assert owner.get(f"{UI}/contacts/{ana['id']}/merge", params={"other": sam["id"]}).json()["error"]["code"] == "merged"
    owner.delete(f"{UI}/contacts/{sam['id']}")
    assert owner.get(f"{UI}/contacts/{samantha['id']}/merge", params={"other": sam["id"]}).json()["error"]["code"] == "gone"
    assert merges(app) == [] and owner.get(f"{UI}/contacts/{samantha['id']}").json()["role"] == "CFO"  # nothing merged


def test_no_agent_merges_by_any_route_or_tool(owner, curator, app):
    from loam import mcp
    sam, samantha = pair(owner, app)
    body = {"other_id": sam["id"], "keep": samantha["id"], "fields": {}, "context_md": "", "seen": {}}
    assert curator.post(f"{API}/contacts/{samantha['id']}/merge", json=body).status_code in (404, 405)
    assert curator.get(f"{API}/contacts/{samantha['id']}/merges").status_code == 404  # nor reads what was merged (3c's route)
    assert [t.name for t in mcp.TOOLS if "merge" in t.name or "merge" in t.path] == ["suggest_contact_merge"]  # suggests, never merges
    assert len(owner.get(f"{UI}/contacts").json()["contacts"]) == 2


def test_a_merge_is_one_write_and_its_aliases_are_repointed_before_the_other_goes(owner, app, monkeypatch):
    """A failure anywhere in it leaves everything as it was."""
    from loam import tags
    a = contact(owner, name="Ana Novak", email="a@example.org", tags=[])
    b = contact(owner, name="Ana Novak", email="b@example.org", tags=["work"])
    c = contact(owner, name="Ana Novak", email="c@example.org", tags=[])
    entry(owner, b["id"], "Coffee")
    merge(owner, b, a)
    before = aliases(app)

    def fail(conn):
        raise RuntimeError("in the merge's write")
    monkeypatch.setattr(tags, "drop_unused", fail)
    with pytest.raises(RuntimeError):
        merge(owner, c, owner.get(f"{UI}/contacts/{b['id']}").json())
    monkeypatch.undo()
    assert aliases(app) == before and len(merges(app)) == 1
    assert owner.get(f"{UI}/contacts/{b['id']}").json()["entry_count"] == 1 and owner.get(f"{UI}/contacts/{c['id']}").json()["tags"] == []


def test_search_finds_the_kept_contact_by_a_moved_entrys_words(owner, app):
    from contextlib import closing
    from loam import db, search
    sam, samantha = pair(owner, app)
    entry(owner, sam["id"], "She is moving to Lisbon")
    merge(owner, samantha, sam)
    with closing(db.connect(app.state.settings.db_path)) as conn:
        hits = {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, "lisbon", date(2026, 10, 22), reader=search.YOU)}
    assert hits == {"contact": [samantha["id"]]}


def test_deleting_a_contact_clears_the_merge_snapshots_naming_it_or_one_merged_into_it(owner, app):
    """No deleted contact's details outlive the delete in an audit (ADR 0065): the ids stay."""
    a = contact(owner, name="Ana Novak", email="a@example.org", tags=[])
    b = contact(owner, name="Ana Novak", email="b@example.org", tags=[])
    c = contact(owner, name="Ana Novak", email="c@example.org", tags=[])
    other = pair(owner, app)
    merge(owner, b, a)
    merge(owner, c, b)  # a and b: aliases of c
    merge(owner, *other)
    owner.delete(f"{UI}/contacts/{c['id']}")
    assert [(m["kept_id"], m["removed_id"], m["snapshot_json"] is None) for m in merges(app)] == [
        (b["id"], a["id"], True), (c["id"], b["id"], True), (other[0]["id"], other[1]["id"], False)]


def test_the_daily_purge_drops_a_merges_snapshot_after_30_days(owner, app):
    from contextlib import closing
    from datetime import UTC, datetime
    from loam import contact_merge, db
    merge(owner, *pair(owner, app))
    at = datetime.fromisoformat(merges(app)[0]["merged_at"].replace("Z", "+00:00"))
    with closing(db.connect(app.state.settings.db_path)) as conn:
        contact_merge.purge(conn, at + contact_merge.UNDO_FOR)
        assert merges(app)[0]["snapshot_json"] is not None  # 30 days: still there
        contact_merge.purge(conn, at + contact_merge.UNDO_FOR + (datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC) - datetime(2026, 1, 1, tzinfo=UTC)))
    assert merges(app)[0]["snapshot_json"] is None and merges(app)[0]["moved_json"] is not None  # the audit by ids stays


def test_your_inbox_lists_a_suggested_merge_open_and_settled(owner, app):
    """One merge row (PR 5 makes them) never breaks the list: shown with its pair and why."""
    from contextlib import closing
    from loam import db
    sam, samantha = pair(owner, app)
    low, high = sorted((sam["id"], samantha["id"]))
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        suggested = conn.execute("INSERT INTO contact_review (kind, subject_id, other_id, rule, created_at) VALUES ('merge', ?, ?, 'name', 'x')",
                                 (low, high)).lastrowid
    [open_] = owner.get(f"{UI}/contact-reviews").json()["reviews"]
    assert {k: open_[k] for k in ("id", "kind", "subject_id", "other_id", "rule", "author", "outcome")} == {
        "id": suggested, "kind": "merge", "subject_id": low, "other_id": high, "rule": "name", "author": "loam", "outcome": None}
    merge(owner, samantha, sam, review_id=suggested)
    [settled] = owner.get(f"{UI}/contact-reviews", params={"state": "settled"}).json()["reviews"]
    assert (settled["id"], settled["outcome"], settled["contact_id"]) == (suggested, "merged", samantha["id"])


# --- undoing a merge (ADR 0065) ------------------------------------------------------------------------------


def undo(owner, merge_id: int):
    return owner.post(f"{UI}/contact-merges/{merge_id}/undo")


def everything(owner, *ids: str) -> dict:
    """What undo must restore: each contact's fields, tags and entries (ids and texts)."""
    out = {}
    for i in ids:
        c = owner.get(f"{UI}/contacts/{i}").json()
        out[i] = ({k: c[k] for k in ("id", "name", "email", "phone", "company", "role", "context_md", "created_at", "created_by_id")},
                  sorted(c["tags"]), sorted((e["id"], e["text"]) for e in owner.get(f"{UI}/contacts/{i}/history").json()["history"]))
    return out


def test_a_clean_undo_puts_both_contacts_back_as_they_were(owner, curator, app):
    sam, samantha = pair(owner, app)
    entry(owner, sam["id"], "Lunch in Bern")
    entry(owner, samantha["id"], "Call about Q4")
    before = everything(owner, sam["id"], samantha["id"])
    merged(app, contact(owner, name="Sam L.", email=None, tags=[]), sam)  # an older alias of Sam's
    old_alias = aliases(app)[0][0]
    waits = moment(curator, "S. Lee").json()["review_id"]
    merge_id = merge(owner, samantha, sam).json()["merge_id"]
    assert owner.get(f"{UI}/contacts/{old_alias}").json()["id"] == samantha["id"]

    done = undo(owner, merge_id)
    assert done.status_code == 200, done.text
    assert done.json() | {"undone_at": None} == {"merge_id": merge_id, "undone_at": None, "kept_id": samantha["id"], "restored_id": sam["id"],
                                                 "fields_kept": [], "entries_added_since": 0, "entries_deleted_since": 0,
                                                 "message": "Sam Lee is back on its own."}
    assert everything(owner, sam["id"], samantha["id"]) == before
    assert owner.get(f"{UI}/contacts/{sam['id']}").json()["modified_at"] == sam["modified_at"]  # the same contact, as it was
    assert sorted(aliases(app)) == [(old_alias, sam["id"], None, None, 1)]  # its own alias gone; the older one points back
    assert owner.get(f"{UI}/contacts/{old_alias}").json()["id"] == sam["id"]
    assert [c["id"] for c in next(r for r in owner.get(f"{UI}/contact-reviews").json()["reviews"] if r["id"] == waits)["candidates"]] == [
        sam["id"], samantha["id"]]  # the match waiting has its candidates back
    [audit] = merges(app)
    assert audit["snapshot_json"] is None and audit["undone_at"] == done.json()["undone_at"]

    again = undo(owner, merge_id)  # idempotent: the same answer, nothing changed
    assert (again.status_code, again.json()) == (200, done.json()) and everything(owner, sam["id"], samantha["id"]) == before


def test_undo_keeps_what_changed_since_and_says_so(owner, curator, app):
    from contextlib import closing
    from loam import db
    sam, samantha = pair(owner, app)
    moved = [entry(owner, sam["id"], t)["id"] for t in ("Lunch in Bern", "Dinner in Basel")]
    keep_all = dict.fromkeys(DETAILS, sam["id"])  # every detail from Sam: Samantha's are written over
    merge_id = merge(owner, samantha, sam, fields=keep_all, context_md="Edited in the view.").json()["merge_id"]
    owner.patch(f"{UI}/contacts/{samantha['id']}", json={"role": "CEO", "context_md": "Changed since."})
    entry(owner, samantha["id"], "Added since")
    owner.delete(f"{UI}/history/{moved[1]}")
    done = undo(owner, merge_id).json()
    assert (done["fields_kept"], done["entries_added_since"], done["entries_deleted_since"]) == (["role", "context_md"], 1, 1)
    assert done["message"] == ("Sam Lee is back on its own. Kept Samantha Lee's role and context: you changed them since."
                               " 1 entry added since stays on Samantha Lee. 1 moved entry was deleted since.")
    now = owner.get(f"{UI}/contacts/{samantha['id']}").json()
    assert {k: now[k] for k in ("name", "email", "phone", "company", "role", "context_md")} == {
        "name": "Samantha Lee", "email": "samantha@example.org", "phone": None, "company": "Example AG", "role": "CEO", "context_md": "Changed since."}
    assert [e["text"] for e in owner.get(f"{UI}/contacts/{sam['id']}/history").json()["history"]] == ["Lunch in Bern"]
    assert [e["text"] for e in owner.get(f"{UI}/contacts/{samantha['id']}/history").json()["history"]] == ["Added since"]

    # The tags the merge added go, the kept contact's own stay; an edited context unchanged since goes back.
    bea = contact(owner, name="Bea Rossi", email=None, tags=["work"], context_md="Bea's.")
    bo = contact(owner, name="Bo Rossi", email=None, tags=["#Garden"], context_md="Bo's.")
    merge_id = merge(owner, bea, bo, context_md="Both, edited.").json()["merge_id"]
    assert sorted(owner.get(f"{UI}/contacts/{bea['id']}").json()["tags"]) == ["Garden", "work"]
    undone = undo(owner, merge_id).json()
    assert undone["fields_kept"] == [] and owner.get(f"{UI}/contacts/{bea['id']}").json()["context_md"] == "Bea's."
    assert owner.get(f"{UI}/contacts/{bea['id']}").json()["tags"] == ["work"] and owner.get(f"{UI}/contacts/{bo['id']}").json()["tags"] == ["Garden"]
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert {r[0] for r in conn.execute("SELECT key FROM tag")} >= {"work", "garden"}


def test_undo_leaves_the_decisions_the_merge_settled_settled(owner, curator, app):
    sam, samantha = pair(owner, app)
    held_ = curator.patch(f"{API}/contacts/{sam['id']}", json={"name": "Samuel Lee"}).json()["held"]["review_id"]
    sam = owner.get(f"{UI}/contacts/{sam['id']}").json()
    undo(owner, merge(owner, samantha, sam).json()["merge_id"])
    settled = {r["id"]: r for r in owner.get(f"{UI}/contact-reviews", params={"state": "settled"}).json()["reviews"]}
    assert settled[held_]["outcome"] == "stale" and settled[held_]["contact"]["id"] == sam["id"]  # the agent asks again


def test_undo_is_refused_while_a_newer_merge_touches_either_contact_or_past_its_snapshot(owner, app):
    from contextlib import closing
    from loam import db
    a = contact(owner, name="Ana Novak", email="a@example.org", tags=[])
    b = contact(owner, name="Ana Novak", email="b@example.org", tags=[])
    c = contact(owner, name="Ana Novak", email="c@example.org", tags=[])
    first = merge(owner, b, a, fields=dict.fromkeys(DETAILS, b["id"])).json()["merge_id"]
    second = merge(owner, c, b, fields=dict.fromkeys(DETAILS, c["id"])).json()["merge_id"]
    before = (aliases(app), everything(owner, c["id"]))
    refused = undo(owner, first)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "newer_merge") and (aliases(app), everything(owner, c["id"])) == before
    assert undo(owner, second).status_code == 200 and undo(owner, first).status_code == 200  # newest first: both
    assert sorted(aliases(app)) == [] and len(owner.get(f"{UI}/contacts").json()["contacts"]) == 3

    late = merge(owner, b, a).json()["merge_id"]
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        conn.execute("UPDATE contact_merge SET merged_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (late,))  # past 30 days, not purged yet
    assert undo(owner, late).json()["error"]["code"] == "too_late"
    gone = merge(owner, c, owner.get(f"{UI}/contacts/{b['id']}").json()).json()["merge_id"]
    owner.delete(f"{UI}/contacts/{c['id']}")  # the snapshot goes with it
    assert undo(owner, gone).json()["error"]["code"] == "too_late"
    assert undo(owner, 999).status_code == 404


def test_undo_is_yours_alone(owner, curator, app):
    merge_id = merge(owner, *pair(owner, app)).json()["merge_id"]
    assert curator.post(f"{API}/contact-merges/{merge_id}/undo").status_code == 404
    assert merges(app)[0]["undone_at"] is None


def test_undo_is_one_write(owner, app, monkeypatch):
    from loam import tags
    sam, samantha = pair(owner, app)
    entry(owner, sam["id"], "Lunch")
    merge_id = merge(owner, samantha, sam).json()["merge_id"]
    before = (aliases(app), merges(app), everything(owner, samantha["id"]))

    def fail(conn):
        raise RuntimeError("in the undo's write")
    monkeypatch.setattr(tags, "drop_unused", fail)
    with pytest.raises(RuntimeError):
        undo(owner, merge_id)
    monkeypatch.undo()
    assert (aliases(app), merges(app), everything(owner, samantha["id"])) == before


def test_search_finds_the_restored_contact_by_its_entries_again(owner, app):
    from contextlib import closing
    from loam import db, search
    sam, samantha = pair(owner, app)
    entry(owner, sam["id"], "She is moving to Lisbon")
    undo(owner, merge(owner, samantha, sam).json()["merge_id"])
    with closing(db.connect(app.state.settings.db_path)) as conn:
        hits = {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, "lisbon", date(2026, 10, 22), reader=search.YOU)}
    assert hits == {"contact": [sam["id"]]}


def test_undo_gives_a_match_back_only_what_its_merge_took_from_its_candidates(owner, curator, app):
    """Two merges touching one waiting match's candidates, undone in either order: each gives back only its own."""
    import json
    from contextlib import closing
    from loam import db
    for order in ("first merge first", "second merge first"):
        a, b, x, y = (contact(owner, name=f"{n} Rossi", email=None, tags=[]) for n in ("Ada", "Bea", "Cleo", "Dina"))
        with closing(db.connect(app.state.settings.db_path)) as conn, conn:
            review = conn.execute("INSERT INTO contact_review (kind, moment_json, candidates_json, author_id, created_at) VALUES ('match', '{}', ?, ?, 'x')",
                                  (json.dumps([a["id"], b["id"], x["id"]]), curator.id)).lastrowid

        def candidates() -> list[str]:
            with closing(db.connect(app.state.settings.db_path)) as conn:
                return json.loads(conn.execute("SELECT candidates_json FROM contact_review WHERE id = ?", (review,)).fetchone()[0])
        first = merge(owner, a, b).json()["merge_id"]  # Bea into Ada
        second = merge(owner, y, x).json()["merge_id"]  # Cleo into Dina
        assert candidates() == [a["id"], y["id"]]
        for merge_id in ((first, second) if order == "first merge first" else (second, first)):
            assert undo(owner, merge_id).status_code == 200, order
        assert candidates() == [a["id"], b["id"], x["id"]], order


def test_the_kept_contacts_page_lists_the_merges_into_it_with_undo_while_it_can_be(owner, app):
    """GET /contacts/{id}/merges (3c's "Merged from …"): within 30 days and not undone, newest first, the merged contact's
    name as it was, and why Undo can't be now."""
    from contextlib import closing
    from loam import db
    sam, samantha = pair(owner, app)
    first = merge(owner, samantha, sam).json()["merge_id"]
    [listed] = owner.get(f"{UI}/contacts/{samantha['id']}/merges").json()["merges"]
    assert {k: listed[k] for k in ("id", "removed_id", "name", "refused")} == {"id": first, "removed_id": sam["id"], "name": "Sam Lee", "refused": None}
    bea = contact(owner, name="Bea Rossi", email=None, tags=[])
    later = merge(owner, bea, owner.get(f"{UI}/contacts/{samantha['id']}").json()).json()["merge_id"]  # Samantha into Bea
    assert owner.get(f"{UI}/contacts/{samantha['id']}/merges").json()["merges"][0]["refused"] == "A later merge touches one of these contacts: undo that one first."
    assert [m["id"] for m in owner.get(f"{UI}/contacts/{bea['id']}/merges").json()["merges"]] == [later]
    undo(owner, later)
    assert owner.get(f"{UI}/contacts/{bea['id']}/merges").json()["merges"] == []
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        conn.execute("UPDATE contact_merge SET merged_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (first,))
    assert owner.get(f"{UI}/contacts/{samantha['id']}/merges").json()["merges"] == []  # past 30 days


# --- suggested merges: loam's duplicate check and agents' suggestions (ADR 0065 §3 §4) ---------------------


def suggested(owner, open_: bool = True) -> list[dict]:
    """The suggested merges in your Inbox: waiting (oldest first), or settled."""
    return [r for r in owner.get(f"{UI}/contact-reviews", params={"state": "open" if open_ else "settled"}).json()["reviews"] if r["kind"] == "merge"]


def lean(*people: tuple) -> list[dict]:
    """Rows as the check reads them: (id, name, email, company)."""
    return [{"id": i, "name": n, "email": e, "company": c} for i, n, e, c in people]


def test_the_duplicate_check_as_a_table():
    """ADR 0065 §4: the same email held by exactly two (any case, spaces aside); a name equal or close at the same company
    (folded: case, accents, punctuation); nothing else. Email pairs first."""
    from loam import contact_merge
    rows = lean(("a", "Ana Novak", "Ana@Example.org ", None), ("b", "Ana N.", "ana@example.org", None),  # the same email, any case
                ("c", "Office", "info@example.com", None), ("d", "Desk", "INFO@example.com", None), ("e", "Front", "info@example.com", None),  # three: shared
                ("f", "Sam Lee", None, "Example AG"), ("g", "Sam Lees", None, "example ag."),  # a letter off, one company folded
                ("h", "Sam", None, "Example AG"), ("i", "Samantha Lee", None, "Example AG"),  # not close: no prefix rule
                ("j", "Bea Rossi", None, None), ("k", "Bea Rossi", None, None),  # no company: never by name
                ("l", "Bea Rossi", None, "Initech"), ("m", "Bea Rossi", None, "Initech AG"),  # another company: no fuzzy companies
                ("n", "Tom Li", None, "Globex"), ("o", "Tom Lu", None, "Globex"), ("p", "Jo Kim", None, "Globex"), ("q", "Bo Kim", None, "Globex"),
                ("r", "A. Smith", None, "Globex"), ("s", "B. Smith", None, "Globex"), ("t", "Ana Smith", None, "Globex"))  # short words
    assert contact_merge.duplicates(rows) == [("a", "b", "email"), ("f", "g", "name"), ("f", "h", "name"), ("g", "h", "name"),  # a word more
                                              ("r", "t", "name")]  # an initial still; Li/Lu, Jo/Bo, A./B. never
    assert contact_merge.duplicates(rows, only="g") == [("f", "g", "name"), ("g", "h", "name")]
    assert contact_merge.duplicates(rows, only="j") == []
    both = lean(("x", "Ana Novak", "ana@example.org", "Example AG"), ("y", "Ana Novak", "ana@example.org", "Example AG"))
    assert contact_merge.duplicates(both) == [("x", "y", "email")]  # one pair, by its email


def test_the_check_compares_names_only_within_a_company(monkeypatch):
    """Linear: a company's group compares its own names; contacts without a company, or alone at theirs, none."""
    from loam import contact_merge, contacts
    calls = []
    real = contacts.close
    monkeypatch.setattr(contacts, "close", lambda a, b: calls.append(1) or real(a, b))
    rows = lean(*[(f"n{i}", f"Person {i}", None, None) for i in range(500)], *[(f"s{i}", f"Solo {i}", None, f"Company {i}") for i in range(200)],
                *[(f"g{i}", f"Member {i}", None, "Example AG") for i in range(10)])
    contact_merge.duplicates(rows)
    assert len(calls) <= 10 * 9 // 2  # the one group's pairs, and nothing for the 700 others
    calls.clear()
    contact_merge.duplicates(rows, only="g3")
    assert len(calls) <= 9  # one contact's check: its group's others


def test_the_backfill_runs_once_and_stops_at_the_cap(app, monkeypatch):
    from contextlib import closing
    from loam import contact_merge, db
    monkeypatch.setattr(contact_merge, "CHECK_MAX", 3)
    with closing(db.connect(app.state.settings.db_path)) as conn:
        assert conn.execute("SELECT contacts_checked_at FROM instance").fetchone()[0] is not None  # a new install: set at start
        with conn:
            conn.execute("UPDATE instance SET contacts_checked_at = NULL")
            for i in range(5):  # five pairs by email, made directly (as before the check existed)
                for side in "ab":
                    conn.execute("INSERT INTO contact (id, name, email, created_at, modified_at, created_by_id, modified_by_id)"
                                 " VALUES (?, ?, ?, 'x', 'x', 0, 0)", (f"{side}{i}", f"Person {side}{i}", f"p{i}@example.org"))
        contact_merge.backfill(conn)
        assert conn.execute("SELECT count(*) FROM contact_review WHERE kind = 'merge'").fetchone()[0] == 3  # the cap
        conn.execute("DELETE FROM contact_review")
        conn.commit()
        contact_merge.backfill(conn)  # the marker: never again
        assert conn.execute("SELECT count(*) FROM contact_review").fetchone()[0] == 0


def test_every_write_to_a_name_email_or_company_checks_that_contact(owner, curator, app):
    """create, a moment's new contact, your edit, an agent's addition applied, your New contact on a match, a merge's kept
    contact: each against its groups, in its write. Never twice for a pair."""
    ana = contact(owner, name="Ana Novak", email="ana@example.org", company=None, tags=[])
    twin = contact(owner, name="A. N.", email="ANA@example.org", company=None, tags=[])  # create
    [s] = suggested(owner)
    assert (s["subject_id"], s["other_id"], s["rule"], s["author"], s["reason"]) == (*sorted((ana["id"], twin["id"])), "email", "loam", None)
    assert [c["name"] for c in s["contacts"]] == [c["name"] for c in sorted((ana, twin), key=lambda c: c["id"])]
    owner.patch(f"{UI}/contacts/{twin['id']}", json={"name": "Ana N."})  # no new pair: the same one waits
    assert len(suggested(owner)) == 1

    bea = contact(owner, name="Bea Rossi", email=None, company="Initech", tags=[])
    bo = contact(owner, name="Bea Rosi", email=None, company=None, tags=[])
    curator.patch(f"{API}/contacts/{bo['id']}", json={"company": "initech"})  # an agent's addition: applied, checked
    assert {(s["rule"], frozenset((s["subject_id"], s["other_id"]))) for s in suggested(owner)} >= {("name", frozenset((bea["id"], bo["id"])))}

    assert moment(curator, "Cleo Varga", email="cleo@example.org", text="Met").json()["matched"] == "created"  # a moment's new contact
    [made] = [c for c in owner.get(f"{UI}/contacts").json()["contacts"] if c["name"] == "Cleo Varga"]
    other = contact(owner, name="Cleo V.", email="Cleo@example.org", company=None, tags=[])
    [pair] = [s for s in suggested(owner) if {s["subject_id"], s["other_id"]} == {made["id"], other["id"]}]
    assert {c["id"]: c["created_by"] for c in pair["contacts"]} == {made["id"]: "curator", other["id"]: "me"}  # an agent's look-alike shows


def test_an_agent_suggests_a_merge_once_and_never_a_pair_you_refused(owner, curator, agent, app):
    from contextlib import closing
    from loam import contacts, db
    reader = agent("reader", "read", "contacts")
    sam = contact(owner, name="Sam Lee", email="sam@example.net", company=None, tags=[])
    samantha = contact(owner, name="Samantha Lee", email="samantha@example.org", company=None, tags=[])
    bea = contact(owner, name="Bea Rossi", email=None, company=None, tags=[])

    def suggest(client, a, b, reason="Same phone in two notes"):
        return client.post(f"{API}/contacts/{a['id']}/merge-suggestions", json={"other_id": b["id"], "reason": reason})
    assert suggest(reader, sam, samantha).status_code == 403  # write and contacts
    for bad in ("", "x" * 301, "two\nlines", "bidi ‮"):
        assert suggest(curator, sam, samantha, bad).status_code == 422, bad
    first = suggest(curator, sam, samantha)
    assert first.status_code == 202 and first.json()["message"].startswith("Your owner decides")
    again = suggest(curator, samantha, sam, "Another reason")  # either order: the same pair
    assert (again.status_code, again.json()["review_id"]) == (202, first.json()["review_id"])
    [s] = suggested(owner)
    assert (s["author"], s["reason"], s["rule"]) == ("curator", "Same phone in two notes", None)
    assert suggest(curator, sam, sam).json()["error"]["code"] == "same_contact"

    # Not the same, with your note: refused for good, to the agent and to the check.
    assert owner.post(f"{UI}/contact-reviews/{s['id']}", json={"action": "dismiss", "note": "Father and daughter"}).status_code == 200
    refused = suggest(curator, sam, samantha)
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "dismissed") and "Father" not in refused.text
    owner.patch(f"{UI}/contacts/{samantha['id']}", json={"email": "SAM@example.net"})  # now the same email: the check skips it
    assert suggested(owner) == []

    # An undone merge: the same, both ways.
    merged_away = contact(owner, name="Bea R.", email=None, company=None, tags=[])
    view = owner.get(f"{UI}/contacts/{bea['id']}/merge", params={"other": merged_away["id"]}).json()
    done = owner.post(f"{UI}/contacts/{bea['id']}/merge", json={"other_id": merged_away["id"], "keep": bea["id"], "fields": view["fields"],
                                                               "context_md": "", "seen": {c["id"]: c["modified_at"] for c in view["contacts"]}}).json()
    assert suggest(curator, bea, merged_away).json()["error"]["code"] == "same_contact"  # an old id is the contact it is now
    owner.post(f"{UI}/contact-merges/{done['merge_id']}/undo")
    assert suggest(curator, merged_away, bea).json()["error"]["code"] == "dismissed"

    # REVIEWS_MAX across kinds: a suggestion past it is 429, with its own advice.
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        for i in range(contacts.REVIEWS_MAX):
            conn.execute("INSERT INTO contact_review (kind, moment_json, candidates_json, author_id, created_at) VALUES ('match', '{}', '[]', ?, 'x')",
                         (curator.id,))
    cleo, clio = contact(owner, name="Cleo", email=None, company=None, tags=[]), contact(owner, name="Clio", email=None, company=None, tags=[])
    full = suggest(curator, cleo, clio)
    assert full.status_code == 429 and "wait until your owner has settled some" in full.json()["error"]["message"]


def test_the_check_never_suggests_more_than_its_cap(owner, app, monkeypatch):
    """At most CHECK_MAX of loam's wait; a pair it skipped comes back the next time either contact changes."""
    from loam import contact_merge
    monkeypatch.setattr(contact_merge, "CHECK_MAX", 2)
    people = [(contact(owner, name=f"Person {i}", email=f"p{i}@example.org", company=None, tags=[]),
               contact(owner, name=f"Person {i} B", email=f"P{i}@example.org", company=None, tags=[])) for i in range(4)]
    pair = lambda i: {people[i][0]["id"], people[i][1]["id"]}  # noqa: E731
    assert [{s["subject_id"], s["other_id"]} for s in suggested(owner)] == [pair(0), pair(1)]  # 2 and 3 skipped
    owner.post(f"{UI}/contact-reviews/{suggested(owner)[0]['id']}", json={"action": "dismiss"})
    owner.patch(f"{UI}/contacts/{people[3][0]['id']}", json={"name": "Person three"})
    assert [{s["subject_id"], s["other_id"]} for s in suggested(owner)] == [pair(1), pair(3)]


def raw(app, *people: tuple) -> None:
    """Contacts written directly, as before loam's check: (id, name, email)."""
    from contextlib import closing
    from loam import db
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        for i, name, email in people:
            conn.execute("INSERT INTO contact (id, name, email, created_at, modified_at, created_by_id, modified_by_id) VALUES (?, ?, ?, 'x', 'x', 0, 0)",
                         (i, name, email))


def view_merge(owner, kept: dict | str, gone: dict | str, fields_from: str | None = None) -> dict:
    """Merge `gone` into `kept` as the view would, every detail from `fields_from` (default: the view's)."""
    k, g = (x if isinstance(x, str) else x["id"] for x in (kept, gone))
    view = owner.get(f"{UI}/contacts/{k}/merge", params={"other": g}).json()
    fields = dict.fromkeys(view["fields"], fields_from) if fields_from else view["fields"]
    r = owner.post(f"{UI}/contacts/{k}/merge", json={"other_id": g, "keep": k, "fields": fields, "context_md": view["context_md"],
                                                     "seen": {c["id"]: c["modified_at"] for c in view["contacts"]}})
    assert r.status_code == 200, r.text
    return r.json()


def test_not_the_same_holds_after_either_is_merged_into_another(owner, curator, app):
    """You said Ana isn't Bo, then merged Ana into Cleo (taking Ana's email, which Bo shares): loam adds no row for
    Cleo and Bo, and an agent asking about Bo and Ana's old id, or Cleo, is refused."""
    ana = contact(owner, name="Ana Novak", email="ana@example.org", company=None, tags=[])
    bo = contact(owner, name="Bo Rossi", email="ANA@example.org", company=None, tags=[])
    [s] = suggested(owner)
    owner.post(f"{UI}/contact-reviews/{s['id']}", json={"action": "dismiss"})
    cleo = contact(owner, name="Cleo Varga", email=None, company=None, tags=[])
    view_merge(owner, cleo, ana, fields_from=ana["id"])  # Cleo takes Ana's email, which Bo holds too
    assert suggested(owner) == []
    for old in (ana, cleo):
        r = curator.post(f"{API}/contacts/{old['id']}/merge-suggestions", json={"other_id": bo["id"], "reason": "Same email"})
        assert (r.status_code, r.json()["error"]["code"]) == (409, "dismissed"), old["name"]


def test_a_merge_and_an_undo_check_the_contacts_they_leave(owner, app):
    """The kept contact, taking an email a third holds, pairs with it; an undo's restored contact pairs with a third that
    took its email meanwhile. Contacts written directly, so no pair waits beforehand."""
    raw(app, ("K0000000000000000000000001", "Kim Kept", "kim@example.org"), ("G0000000000000000000000001", "Gus Gone", "gus@example.org"),
        ("T0000000000000000000000001", "Tea Third", "GUS@example.org"))
    view_merge(owner, "K0000000000000000000000001", "G0000000000000000000000001", fields_from="G0000000000000000000000001")
    assert [{s["subject_id"], s["other_id"], s["rule"]} for s in suggested(owner)] == [{"K0000000000000000000000001", "T0000000000000000000000001", "email"}]

    raw(app, ("K0000000000000000000000002", "Kai Kept", "kai@example.org"), ("G0000000000000000000000002", "Gil Gone", "gil@example.org"))
    done = view_merge(owner, "K0000000000000000000000002", "G0000000000000000000000002", fields_from="K0000000000000000000000002")
    raw(app, ("T0000000000000000000000002", "Tom Third", "gil@example.org"))  # gil@ held by Tom alone while Gil is merged away
    owner.post(f"{UI}/contact-merges/{done['merge_id']}/undo")
    assert {frozenset((s["subject_id"], s["other_id"])) for s in suggested(owner)} >= {
        frozenset(("G0000000000000000000000002", "T0000000000000000000000002"))}


def test_the_cap_counts_only_loams_own_suggestions(owner, app, monkeypatch):
    """Agents' suggestions have their own limit (REVIEWS_MAX): however many wait, loam still adds up to CHECK_MAX."""
    from contextlib import closing
    from loam import contact_merge, db
    monkeypatch.setattr(contact_merge, "CHECK_MAX", 2)
    agent_id = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "suggester", "scopes": ["read", "write", "contacts"]})).json()["id"]
    with closing(db.connect(app.state.settings.db_path)) as conn, conn:
        for i in range(3):
            conn.execute("INSERT INTO contact_review (kind, author_id, subject_id, other_id, reason, created_at) VALUES ('merge', ?, ?, ?, 'r', 'x')",
                         (agent_id, f"A{i}", f"B{i}"))
    for i in range(3):
        contact(owner, name=f"Person {i}", email=f"p{i}@example.org", company=None, tags=[])
        contact(owner, name=f"Person {i} B", email=f"P{i}@example.org", company=None, tags=[])
    assert sum(1 for s in suggested(owner) if s["author"] == "loam") == 2
