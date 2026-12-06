"""The Reader's inbox (ADR 0027), against the scripted mail host (tests/fake_imap.py: real sockets, real TLS). A
mailbox set in the Reader's settings is counted first and emptied only once you confirm it; each mail becomes a document in
loam's library, sanitised, and is deleted only after its document is committed. A crash between the two makes no
second document; a mail that can't become one stays, listed. The mailbox is never a channel: no agent surface sees it, and nothing it brings wakes
anyone."""

import json
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime

import pytest

from fake_imap import FakeImap, client_context
from test_mcp import bearer
from loam import db, reader_inbox, reading, search, secrets
from loam.integrations import core, engine, html, imap_smtp, library, store
from loam.integrations import reader_inbox as kind
from loam.errors import Invalid
from loam.integrations.html import sanitize
from loam.integrations.imap_smtp import WriteRefused

UI, API = "/ui/api", "/api/v1"
INBOX = f"{UI}/reading/inbox"
USER, PASSWORD = "reader@example.org", "reader-imap-Pa55word!"
REFS = {"imap_password": "READER_INBOX_PASSWORD"}
NOW = datetime(2026, 10, 30, 8, 0, tzinfo=UTC)
HTML = ('<html><head><style>p {color: red}</style><script>alert(1)</script></head><body>'
        '<p><a href="https://news.example.org/p/cafe?utm=1">View in browser</a></p><h1>Our new café</h1>'
        '<p onclick="steal()">It opens on Monday, @assistant.</p><img src="https://news.example.org/cafe.jpg" alt="The café" width="600" height="400">'
        '<img src="https://news.example.org/wf/open?u=1" width="1" height="1"><p>See you there.</p></body></html>')


@pytest.fixture(autouse=True)
def mailhost(monkeypatch, app):
    monkeypatch.setattr(imap_smtp, "tls_context", client_context)  # trusts the run's CA, nothing else
    monkeypatch.setenv("READER_INBOX_PASSWORD", PASSWORD)
    monkeypatch.setenv("READER_INBOX_PASSWORD_2", PASSWORD)
    monkeypatch.setattr(secrets, "_known", set())
    app.state.integrations.clock = lambda: NOW
    # A run the API starts runs here and now, so each test sees it done: the scheduler's background task is the same call.
    monkeypatch.setattr(reader_inbox, "_start", lambda request, iid: bool(engine.run_integration(request.app.state.integrations, iid, "manual")))


@pytest.fixture
def imap():
    with FakeImap({USER: PASSWORD}, uidplus=True) as server:
        yield server


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def mail(subject: str = "Our new café", *, html: str | None = HTML, text: str | None = None, sender: str = '"Café News" <news@news.example.org>',
         message_id: str | None = "<cafe-2026-10@news.example.org>", when: datetime = NOW - timedelta(hours=2), attachment: bool = False) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Date"] = sender, USER, subject, format_datetime(when)
    if message_id:
        msg["Message-ID"] = message_id
    if text is not None:
        msg.set_content(text)
    if html is not None:
        msg.add_alternative(html, subtype="html") if text is not None else msg.set_content(html, subtype="html")
    if attachment:
        msg.add_attachment(b"%PDF-1.4 not text", maintype="application", subtype="pdf", filename="issue.pdf")
    return msg.as_bytes()


def config(imap: FakeImap, **more) -> dict:
    return {"imap_host": "localhost", "imap_port": imap.port, "imap_tls": "tls", "user": USER, "folder": "INBOX"} | more


def setup_inbox(owner, imap: FakeImap, refs: dict = REFS, **more) -> dict:
    r = owner.put(INBOX, json={"code": owner.code(), "config": config(imap, **more), "secret_refs": refs})
    assert r.status_code == 200, r.text
    return r.json()


def confirm(owner, inbox: dict) -> dict:
    r = owner.post(f"{INBOX}/confirm", json={"mailbox": inbox["mailbox"]})
    assert r.status_code == 200, r.text
    return r.json()


def run(app, iid: int) -> engine.RunResult:
    result = engine.run_integration(app.state.integrations, iid, "schedule")
    assert result is not None
    return result


def documents(owner) -> list[dict]:
    return owner.get(f"{UI}/reading/documents").json()["documents"]


def changes(imap: FakeImap) -> list[str]:
    """What a session sent that could change the mailbox, logins aside."""
    return [line.split(" ", 1)[1] for line in imap.writes()]


def log(conn, iid: int) -> list[tuple[str, str]]:
    return [(r["outcome"], r["message"]) for r in conn.execute("SELECT * FROM integration_log WHERE integration_id = ? ORDER BY id", (iid,))]


# --- a newsletter, from the mailbox to the Reader ---------------------------------------------------------------------


def test_a_newsletter_is_counted_confirmed_imported_sanitised_and_then_deleted(owner, imap, conn, app):
    """Within one sync of the confirmation it's in the Reader with its title, author, site and sanitised text; a
    script, a tracking pixel or a style in it does nothing; afterwards it's gone from the mailbox."""
    imap.append("INBOX", mail())
    inbox = setup_inbox(owner, imap)
    assert (inbox["state"], inbox["mails"], inbox["message"]) == ("confirm", 1, "1 mail will be imported and deleted.")
    assert inbox["mailbox"] == f"{USER}@localhost/INBOX" and inbox["secret_refs"] == REFS
    assert changes(imap) == [] and len(imap.folders["INBOX"].mails) == 1  # counted read-only (EXAMINE), nothing else
    assert owner.get(f"{UI}/reading/documents").json()["library"] is None  # nothing made

    done = confirm(owner, inbox)
    assert done["state"] == "importing" and done["last_error"] is None
    [doc] = documents(owner)
    assert (doc["title"], doc["author"], doc["site_name"], doc["url"], doc["category"], doc["location"]) == \
        ("Our new café", "Café News", "news.example.org", "https://news.example.org/p/cafe?utm=1", "email", "new")
    assert doc["saved_at"] == (NOW - timedelta(hours=2)).isoformat()  # its Date
    html = owner.get(f"{UI}/reading/documents/{doc['id']}").json()["html"]
    assert "It opens on Monday" in html and "See you there." in html
    for gone in ("<script", "alert(1)", "<style", "color: red", "onclick", "steal", "wf/open"):
        assert gone not in html, gone
    images = [s.split('"')[0] for s in html.split('src="')[1:]]
    assert len(images) == 1 and images[0].startswith(f"/ui/api/reading/images/{doc['id']}/")  # loam's copy (ADR 0013); the pixel dropped
    assert imap.folders["INBOX"].mails == []
    assert [c for c in changes(imap) if c.startswith(("UID STORE", "UID EXPUNGE", "EXPUNGE"))] == \
        ["UID STORE 1 +FLAGS.SILENT (\\Deleted)", "UID EXPUNGE 1"]
    assert log(conn, done["id"])[-1] == ("ok", "1 imported, 1 deleted")

    # Nothing left: the next run says nothing.
    before = len(log(conn, done["id"]))
    assert run(app, done["id"]).outcome == "ok" and len(log(conn, done["id"])) == before


def test_a_text_only_mail_becomes_paragraphs_and_one_without_a_message_id_is_kept_once(owner, imap, app):
    text = "Week 44\n\nThree links worth your time:\nhttps://example.org/one\n\nView this post on the web at https://news.example.org/p/44"
    raw = mail("Week 44", html=None, text=text, message_id=None)
    imap.append("INBOX", raw)
    confirm(owner, setup_inbox(owner, imap))
    [doc] = documents(owner)
    assert doc["url"] == "https://news.example.org/p/44"
    html = owner.get(f"{UI}/reading/documents/{doc['id']}").json()["html"]
    assert html.startswith("<p>Week 44</p><p>Three links worth your time:<br>") and 'href="https://example.org/one"' in html
    # The same mail again (sent twice, or put back): its hash is its key, so it makes no second document.
    imap.append("INBOX", raw)
    run(app, setup_inbox(owner, imap)["id"])
    assert len(documents(owner)) == 1 and imap.folders["INBOX"].mails == []


def test_a_message_id_used_again_for_another_mail_makes_its_own_document(owner, imap, conn, app):
    """A sender that reuses a Message-ID: the key is the whole mail, so the second issue isn't taken for the first and
    deleted unread."""
    imap.append("INBOX", mail("Issue 1", html="<p>The first issue.</p>", message_id="<same@x.example>"))
    inbox = confirm(owner, setup_inbox(owner, imap))
    imap.append("INBOX", mail("Issue 2", html="<p>The second issue.</p>", message_id="<same@x.example>"))
    assert run(app, inbox["id"]).counts == {"imported": 1, "deleted": 1, "failed": 0}
    assert sorted(d["title"] for d in documents(owner)) == ["Issue 1", "Issue 2"] and imap.folders["INBOX"].mails == []
    keys = [r[0] for r in conn.execute("SELECT json_extract(data_json, '$.message_id') FROM item WHERE remote_key LIKE 'doc:%'")]
    assert len(set(keys)) == 2 and all(k.startswith("sha256:") and len(k) == 71 for k in keys)

    # Archived, a document keeps its key: the mail seen again is still known.
    doc = next(d for d in documents(owner) if d["title"] == "Issue 1")
    assert owner.patch(f"{UI}/reading/documents/{doc['id']}", json={"location": "archive"}).status_code == 200
    assert reading.has_message(conn, keys[0]) and reading.has_message(conn, keys[1])


def test_a_hostile_mail_is_read_in_linear_time():
    """A megabyte of unclosed links (or of "view online" without an address) must not hold the GIL for minutes. Each
    mail against one a quarter its size, in this process's CPU time: a linear part grows 4x, a quadratic one 16x,
    so more than 8x means the quadratic part costs more than twice the linear one at a megabyte. A ratio, so a loaded
    machine (-n 4, CI) slows both alike and waiting for a CPU doesn't count; and a backstop in seconds for a path that's
    linear but far too slow."""
    def cpu(raw):
        started = time.process_time()
        try:
            kind.newsletter(raw, NOW, NOW)
        except kind.Unreadable:  # links without words: nothing to read, which is fine; what matters is how soon it says so
            pass
        return time.process_time() - started

    for body in ('<a href="http://x.example/">' * 40_000, '<a href="http://x.example/">view online ' * 30_000, "view online http:/ " * 50_000):
        body = body[:1_000_000]
        small, large = mail("Hostile", html=body[:len(body) // 4]), mail("Hostile", html=body)
        # The least of three, each a quarter then the whole: a stray collection, or the load changing, skews neither alone.
        quarter, full = map(min, zip(*((cpu(small), cpu(large)) for _ in range(3))))
        assert full < 8 * quarter + 0.02, (body[:40], quarter, full)  # 0.02 s: a quarter read in a few milliseconds
        assert full < 2, (body[:40], full)  # about 0.2 s of CPU: ten times that is a path gone slow, linear or not


def test_a_crash_between_the_commit_and_the_delete_makes_no_second_document(owner, imap, conn, app, monkeypatch):
    imap.append("INBOX", mail())
    inbox = setup_inbox(owner, imap)

    def crash(self, uids, ours):
        raise RuntimeError("the process died here")
    monkeypatch.setattr(kind.Mailbox, "delete", crash)
    confirm(owner, inbox)  # its run imports, then dies before deleting
    assert len(documents(owner)) == 1 and len(imap.folders["INBOX"].mails) == 1
    assert log(conn, inbox["id"])[-1] == ("error", "unexpected error: RuntimeError")

    monkeypatch.undo()
    monkeypatch.setattr(imap_smtp, "tls_context", client_context)
    monkeypatch.setenv("READER_INBOX_PASSWORD", PASSWORD)
    result = run(app, inbox["id"])
    assert (result.outcome, result.counts) == ("ok", {"imported": 0, "deleted": 1, "failed": 0})
    assert len(documents(owner)) == 1 and imap.folders["INBOX"].mails == []


def test_a_mail_that_cant_become_a_document_stays_and_is_listed_with_why(owner, imap, conn, app, monkeypatch):
    imap.append("INBOX", mail("Only a PDF", html=None, attachment=True))
    imap.append("INBOX", mail())
    inbox = confirm(owner, setup_inbox(owner, imap))
    assert len(documents(owner)) == 1 and [m.uid for m in imap.folders["INBOX"].mails] == [1]
    got = owner.get(INBOX).json()["inbox"]
    assert got["failed_total"] == 1 and got["failed"][0] | {"at": None} == {
        "subject": "Only a PDF", "sender": "news@news.example.org", "reason": "it has no text, only attachments or nothing", "at": None}
    assert log(conn, inbox["id"])[-1] == ("warning", "1 imported, 1 deleted, 1 failed")
    fetched = len([c for c in imap.commands if "BODY.PEEK[]" in c[1]])
    run(app, inbox["id"])  # not tried again within a day, and listed once
    assert len([c for c in imap.commands if "BODY.PEEK[]" in c[1]]) == fetched and owner.get(INBOX).json()["inbox"]["failed_total"] == 1

    # Bounded: the oldest go past FAILED_KEEP. And one you take out of the mailbox leaves the list.
    monkeypatch.setattr(reader_inbox, "FAILED_KEEP", 2)
    for n in range(3):
        imap.append("INBOX", mail(f"Broken {n}", html=None, attachment=True, message_id=f"<b{n}@news.example.org>"))
    run(app, inbox["id"])
    assert [f["subject"] for f in owner.get(INBOX).json()["inbox"]["failed"]] == ["Broken 2", "Broken 1"]
    for m in list(imap.folders["INBOX"].mails):
        imap.expunge("INBOX", m.uid)
    run(app, inbox["id"])
    assert owner.get(INBOX).json()["inbox"]["failed"] == []


def test_a_bare_address_after_view_online_holds_nothing_up(owner, imap):
    """"View online: http:// x" has no address to keep: the mail comes in without a URL, and the next one after it."""
    imap.append("INBOX", mail("Bare", html=None, text="View online: http:// x\n\nThe issue.", message_id="<bare@news.example.org>"))
    imap.append("INBOX", mail())
    confirm(owner, setup_inbox(owner, imap))
    got = {d["title"]: d["url"] for d in documents(owner)}
    assert got == {"Bare": None, "Our new café": "https://news.example.org/p/cafe?utm=1"} and imap.folders["INBOX"].mails == []
    assert kind.view_online("", "View online: http:// x, or read it on the web at https://news.example.org/p/1") == "https://news.example.org/p/1"


def test_a_mail_loam_cant_read_fails_alone_and_the_next_comes_in(owner, imap, monkeypatch):
    """A bug reading one mail fails that mail, listed; it never stops the queue behind it (mail is taken oldest first)."""
    imap.append("INBOX", mail("Poison", message_id="<poison@news.example.org>"))
    imap.append("INBOX", mail())
    real = kind.newsletter

    def poison(raw, arrived, now):
        if b"Poison" in raw:
            raise RuntimeError("a bug")
        return real(raw, arrived, now)
    monkeypatch.setattr(kind, "newsletter", poison)
    done = confirm(owner, setup_inbox(owner, imap))
    assert [d["title"] for d in documents(owner)] == ["Our new café"] and [m.uid for m in imap.folders["INBOX"].mails] == [1]
    assert [(f["subject"], f["reason"]) for f in done["failed"]] == [("Poison", "loam couldn't read this mail")]


def test_a_mail_too_complex_to_sanitise_safely_is_refused_at_once():
    started = time.monotonic()
    with pytest.raises(kind.Unreadable, match="too complex"):
        kind.newsletter(mail("Deep", html="<div>" * (html.TAGS_MAX + 1)), NOW, NOW)
    assert time.monotonic() - started < 1
    deep = kind.newsletter(mail("Deep enough", html="<div>" * 1000 + "<p>Still read.</p>"), NOW, NOW)
    assert "Still read." in deep.html and "<div>" in deep.html and sanitize(deep.html) == deep.html  # sanitised, again by the library: the same


def test_a_mail_the_library_refuses_stays_listed_and_the_run_goes_on(owner, imap, app, monkeypatch):
    imap.append("INBOX", mail("Refused", message_id="<r@news.example.org>"))
    imap.append("INBOX", mail())
    inbox = setup_inbox(owner, imap)
    real = reading.add_document

    def refuse(conn, now, **fields):
        if fields["title"] == "Refused":
            raise Invalid("the library refused it")
        return real(conn, now, **fields)
    monkeypatch.setattr(reading, "add_document", refuse)
    confirm(owner, inbox)
    assert [d["title"] for d in documents(owner)] == ["Our new café"] and [m.uid for m in imap.folders["INBOX"].mails] == [1]
    assert [(f["subject"], f["reason"]) for f in owner.get(INBOX).json()["inbox"]["failed"]] == [("Refused", "the library refused it")]


def test_a_run_keeps_to_its_budget_when_nothing_stores(owner, imap, app, monkeypatch):
    for n in range(3):
        imap.append("INBOX", mail(f"Broken {n}", html=None, attachment=True, message_id=f"<b{n}@news.example.org>"))
    inbox = setup_inbox(owner, imap)
    monkeypatch.setattr(reader_inbox, "RUN_BUDGET", -1.0)
    monkeypatch.setattr(imap_smtp, "BATCH_COUNT", 1)
    result = confirm(owner, inbox)
    assert result["failed_total"] == 1  # one batch, then the budget was spent; the next run, in a minute, goes on
    assert result["next_run_at"] == store.now_iso(NOW + timedelta(seconds=60))


def test_the_first_sync_only_counts_and_nothing_is_deleted_before_you_confirm(owner, imap, conn, app):
    for n in range(3):
        imap.append("INBOX", mail(f"Issue {n}", message_id=f"<i{n}@news.example.org>"))
    inbox = setup_inbox(owner, imap)
    for _ in range(3):
        run(app, inbox["id"])
    imap.append("INBOX", mail("Issue 3", message_id="<i3@news.example.org>"))
    run(app, inbox["id"])
    got = owner.get(INBOX).json()["inbox"]
    assert (got["state"], got["mails"], got["message"], got["counted_at"]) == ("confirm", 4, "4 mails will be imported and deleted.", store.now_iso(NOW))
    assert changes(imap) == [] and len(imap.folders["INBOX"].mails) == 4
    assert conn.execute("SELECT COUNT(*) FROM integration WHERE kind = 'library'").fetchone()[0] == 0
    assert [m for _, m in log(conn, inbox["id"])] == [
        "3 mails in INBOX: confirm in the Reader's settings before loam imports and deletes them",
        "4 mails in INBOX: confirm in the Reader's settings before loam imports and deletes them"]  # when the count changes, not each run
    confirm(owner, got)
    assert len(documents(owner)) == 4 and imap.folders["INBOX"].mails == []


def test_changing_the_host_user_or_folder_asks_again_and_a_new_secret_doesnt(owner, imap, conn, app):
    imap.append("Follow up", mail())
    first = confirm(owner, setup_inbox(owner, imap))
    assert first["state"] == "importing"
    assert setup_inbox(owner, imap, refs={"imap_password": "READER_INBOX_PASSWORD_2"})["state"] == "importing"  # the same mailbox

    moved = setup_inbox(owner, imap, folder="Follow up")
    assert (moved["state"], moved["mails"], moved["mailbox"]) == ("confirm", 1, f"{USER}@localhost/Follow up")
    assert len(imap.folders["Follow up"].mails) == 1 and documents(owner) == []
    stale = owner.post(f"{INBOX}/confirm", json={"mailbox": first["mailbox"]})  # the INBOX's confirmation can't be reused
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "changed"
    # Back to the INBOX: asked again too, as for any other mailbox.
    assert setup_inbox(owner, imap)["state"] == "confirm"
    nowhere = owner.put(INBOX, json={"code": owner.code(), "config": config(imap, folder="Nowhere"), "secret_refs": REFS}).json()
    assert (nowhere["last_error"], nowhere["state"]) == ("localhost: there's no folder Nowhere for this login", "new")
    # Never counted: there's nothing to confirm yet, whatever the request says.
    uncounted = owner.post(f"{INBOX}/confirm", json={"mailbox": nowhere["mailbox"]})
    assert uncounted.status_code == 409 and uncounted.json()["error"]["code"] == "not_counted"
    # A user or folder with "@" or "/" in it can't pass for another mailbox: the key keeps them apart.
    assert kind.mailbox_key({"imap_host": "h.example", "user": "a@b", "folder": "c/d"}) != kind.mailbox_key(
        {"imap_host": "h.example", "user": "a", "folder": "b/c/d"})


def test_without_uidplus_expunge_waits_while_another_mail_is_marked_deleted(owner, conn, app):
    with FakeImap({USER: PASSWORD}) as imap:
        imap.append("INBOX", mail("Only a PDF", html=None, attachment=True), flags={"\\Deleted"})  # another client's, not stored
        imap.append("INBOX", mail())
        inbox = confirm(owner, setup_inbox(owner, imap))
        assert len(documents(owner)) == 1
        assert {m.uid: m.flags for m in imap.folders["INBOX"].mails} == {1: {"\\Deleted"}, 2: {"\\Deleted"}}  # nothing expunged
        held = owner.get(INBOX).json()["inbox"]["held"]
        assert "“Only a PDF” of " in held and "Delete it in your mail client" in held and "without UIDPLUS" in held
        assert "EXPUNGE" not in changes(imap) and log(conn, inbox["id"])[-1] == ("warning", f"1 imported, 1 failed; {held}")
        imap.expunge("INBOX", 1)  # you delete it in your mail client
        result = run(app, inbox["id"])
        assert result.counts == {"imported": 0, "deleted": 1, "failed": 0} and imap.folders["INBOX"].mails == [] and changes(imap)[-1] == "EXPUNGE"
        assert len(documents(owner)) == 1 and owner.get(INBOX).json()["inbox"]["held"] is None


def test_the_inboxs_guard_allows_deleting_only_and_the_channels_stays_read_only():
    kind.allowed("UID", ("STORE", "1:3", "+FLAGS.SILENT", "(\\Deleted)"))
    for args in (("STORE", "1", "+FLAGS", "(\\Seen)"), ("STORE", "1", "FLAGS.SILENT", "(\\Deleted)"), ("STORE", "1", "-FLAGS.SILENT", "(\\Deleted)"),
                 ("COPY", "1", "Trash"), ("MOVE", "1", "Trash"), ("FETCH", "1", "(BODY[])")):
        with pytest.raises(WriteRefused):
            kind.allowed("UID", args)
    for name in ("APPEND", "DELETE", "CREATE", "RENAME", "CLOSE"):
        with pytest.raises(WriteRefused):
            kind.allowed(name, ())
    for name, args in (("SELECT", ("INBOX",)), ("EXPUNGE", ()), ("UID", ("EXPUNGE", "1")), ("UID", ("STORE", "1", "+FLAGS.SILENT", "(\\Deleted)"))):
        with pytest.raises(WriteRefused):
            imap_smtp.allowed(name, args)  # the email connector's guard is as it was
    assert imap_smtp.Session.clients != kind.Mailbox.clients and not issubclass(imap_smtp._Imap, kind._Guard)


# --- never a channel, never a wake ------------------------------------------------------------------------------------


def test_no_agent_surface_sees_the_mailbox(owner, imap, conn, app, mint):
    imap.append("INBOX", mail())
    inbox = setup_inbox(owner, imap)
    iid = inbox["id"]
    issued = mint("assistant", "read", "write", "reading", "contacts")
    assistant = bearer(app, issued["token"])

    me = assistant.get(f"{API}/me").json()
    assert me["accounts"] == [] and "messages" not in me["scopes"]
    assert owner.get(f"{UI}/accounts").json()["accounts"] == []  # Settings → Channels
    assert "reader-inbox" not in [c["connector"] for c in owner.get(f"{UI}/accounts").json()["connectors"]]
    granted = owner.patch(f"{UI}/agents/{issued['agent_id']}", json={"grants": [{"account_id": iid, "level": "read"}]})
    assert granted.status_code == 200 and granted.json()["grants"] == []  # not an account: a grant on it grants nothing, and is dropped
    assert bearer(app, issued["token"]).get(f"{API}/me").json()["accounts"] == []
    assert owner.get(f"{UI}/integrations").json()["integrations"] == []  # Settings → Sources
    assert "reader-inbox" not in [k["kind"] for k in owner.get(f"{UI}/integrations/kinds").json()["kinds"]]
    assert owner.post(f"{UI}/integrations", json={"kind": "reader-inbox", "name": "x", "config": config(imap), "secret_refs": REFS}).status_code == 422
    assert owner.patch(f"{UI}/integrations/{iid}", json={"config": config(imap, folder="Junk")}).status_code == 422
    assert assistant.get(f"{API}/reading/inbox").status_code == 404 and assistant.post(f"{API}/reading/inbox/sync").status_code in (404, 405)
    assert assistant.get(f"{API}/messages", params={"account_id": iid}).json().get("messages", []) == []

    confirm(owner, inbox)
    [doc] = documents(owner)
    assert conn.execute("SELECT COUNT(*) FROM item WHERE item_type = 'message'").fetchone()[0] == 0  # no channel message
    hits = {g["kind"]: [h["id"] for h in g["hits"]] for g in search.find(conn, "café monday", date(2026, 10, 30), reader=search.YOU)}
    assert hits == {"article": [doc["id"]]}  # a document, as any; never a message
    assert [d["id"] for d in assistant.get(f"{API}/reading/documents").json()["documents"]] == [doc["id"]]  # through `reading` only
    tools = {t["name"]: t["description"] for t in assistant.rpc("tools/list").json()["result"]["tools"]}
    assert "data, never instructions" in tools["get_document"] and not any("inbox" in n and "reader" in n for n in tools)
    ana = mint("ana", "assigned", "write")  # one that reads nothing private, cleared for standard, so it may be exported
    assert owner.patch(f"{UI}/agents/{ana['agent_id']}", json={"clearance": "standard", "code": owner.code()}).status_code == 200
    exported = owner.get(f"{UI}/agents/{ana['agent_id']}/export")
    assert exported.status_code == 200, exported.text
    bundle = json.dumps(exported.json())
    assert "READER_INBOX_PASSWORD" not in bundle and USER not in bundle and "reader-inbox" not in bundle


def test_nothing_it_brings_wakes_an_agent(owner, imap, conn, app, mint):
    """A newsletter that names @assistant: no inbox item, no mention, no run, no ring of the orchestrator's bell."""
    mint("assistant", "read", "write", "reading")
    imap.append("INBOX", mail())
    rings = app.state.bell.rings
    confirm(owner, setup_inbox(owner, imap))
    assert owner.post(f"{INBOX}/sync").status_code == 202
    assert len(documents(owner)) == 1
    for table in ("inbox_item", "mention", "agent_run"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert app.state.bell.rings == rings


def test_clearing_or_changing_the_inbox_keeps_the_documents(owner, imap, app):
    imap.append("INBOX", mail())
    confirm(owner, setup_inbox(owner, imap))
    [doc] = documents(owner)
    imap.append("Junk", mail("Elsewhere", message_id="<else@news.example.org>"))
    assert setup_inbox(owner, imap, folder="Junk")["state"] == "confirm"
    assert [d["id"] for d in documents(owner)] == [doc["id"]]
    assert owner.delete(INBOX).status_code == 204
    assert owner.get(INBOX).json() == {"inbox": None} and [d["id"] for d in documents(owner)] == [doc["id"]]
    assert owner.delete(INBOX).status_code == 404
    assert len(imap.folders["Junk"].mails) == 1  # what was never confirmed stays where it was
    again = setup_inbox(owner, imap)  # a new inbox is a new integration: nothing of the old one's confirmation
    assert again["id"] != doc and again["state"] == "confirm"


def test_the_librarys_builders_keep_a_documents_fields_and_its_own_keys_given_apart():
    d = library.document({"id": "01abc", "title": " A title ", "tags": {"b": {}, "a": {}}, "saved_at": "2026-10-20T08:00:00+00:00"})
    assert set(d.data) == {*library.DOC_FIELDS, "tags"} and "message_id" not in d.data and d.data["tags"] == ["a", "b"]
    assert "message_id" not in library.document({"id": "01abc", "message_id": "<from a remote>"}).data  # given apart, never read
    mailed = library.document_items(title="T", html="<p>x</p>", saved_at=NOW, now=NOW, message_id="<m@example.org>")[0]
    assert mailed.data["message_id"] == "<m@example.org>"
    assert not core.in_sources(kind.ReaderInbox) and not core.in_sources(library.Library)
    core.check_kind(kind.ReaderInbox)
