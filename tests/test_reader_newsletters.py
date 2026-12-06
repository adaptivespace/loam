"""The Reader's newsletters: listed by sender from the library's mail, renamed, and unsubscribed from by what their
mails say: One-Click (RFC 8058) by loam itself through the public fetch's rules, else a link or a mailto for you to
open, else a link found in an older issue's text. A fake web (httpx.MockTransport) and a fake resolver stand in for the
internet, as in tests/test_reader_save.py."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime

import httpx
import pytest

from test_mcp import bearer
from test_reading_images import DNS, resolve
from loam import db, reading
from loam.integrations import reader_inbox as kind

UI, API = "/ui/api", "/api/v1"
NEWS = f"{UI}/reading/newsletters"
NOW = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
WEEKLY, DIGEST = "letters@weekly.example", "hello@digest.example"
ONE_CLICK = {"https": "https://weekly.example/leave?u=42", "mailto": "mailto:leave@weekly.example?subject=unsubscribe", "one_click": True}
FOOTER = ('<p>This week: three essays.</p><p>You get this because you subscribed. '
          '<a href="https://digest.example/manage?u=7">Unsubscribe</a> · <a href="https://digest.example/web">View online</a></p>')


class Web:
    """What a sender's server answers a POST to /leave, and the requests loam made."""

    def __init__(self):
        self.answer = httpx.Response(200, text="You're unsubscribed")
        self.seen: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        return self.answer


@pytest.fixture
def web(app, monkeypatch):
    w = Web()
    monkeypatch.setitem(DNS, "weekly.example", ["93.184.216.40"])
    monkeypatch.setitem(DNS, "inside.weekly.example", ["10.0.0.9"])
    app.state.integrations.web_transport = w.transport
    app.state.integrations.web_resolve = resolve
    app.state.integrations.clock = lambda: NOW
    return w


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def issue(conn, sender: str, title: str, *, hours: int, author: str | None = None, unsubscribe: dict | None = None, html: str = "<p>An issue.</p>",
          category: str = "email") -> str:
    return reading.add_document(conn, NOW, saved_at=NOW - timedelta(hours=hours), title=title, html=html, author=author, site_name=sender.split("@")[1],
                                category=category, message_id=f"sha256:{title}", sender=sender, unsubscribe=unsubscribe)


def listed(owner) -> dict[str, dict]:
    r = owner.get(NEWS)
    assert r.status_code == 200, r.text
    return {n["sender"]: n for n in r.json()["newsletters"]}


# --- What a mail says about leaving its list --------------------------------------------------------------------------


def test_list_unsubscribe_gives_its_https_and_mailto_and_one_click_only_with_the_post_header():
    both = "<mailto:leave@weekly.example?subject=unsubscribe>, <https://weekly.example/leave?u=42>"
    assert kind.unsubscribe_of(both, "List-Unsubscribe=One-Click") == ONE_CLICK
    assert kind.unsubscribe_of(both, None) == ONE_CLICK | {"one_click": False}
    assert kind.unsubscribe_of("<http://weekly.example/leave>, <ftp://x>", "List-Unsubscribe=One-Click") is None  # https or mailto only
    assert kind.unsubscribe_of("<mailto:leave@weekly.example>", "List-Unsubscribe=One-Click") == {
        "https": None, "mailto": "mailto:leave@weekly.example", "one_click": False}  # One-Click needs an https address
    assert kind.unsubscribe_of(None, None) is None and kind.unsubscribe_of("leave please", None) is None
    assert kind.unsubscribe_of("<javascript:alert(1)>, <data:text/html,hi>", "List-Unsubscribe=One-Click") is None  # never a script


def test_a_stored_way_out_is_checked_again_as_its_read(owner, conn):
    """Whatever wrote a document's `unsubscribe`, only an https address or a mailto is ever handed out."""
    issue(conn, WEEKLY, "Issue 12", hours=5, unsubscribe={"https": "javascript:alert(1)", "mailto": "data:text/html,hi", "one_click": True},
          html="<p>No footer.</p>")
    assert owner.get(f"{NEWS}/{WEEKLY}").json()["unsubscribe"]["how"] is None
    assert owner.post(f"{NEWS}/{WEEKLY}/unsubscribe").status_code == 422


def test_one_click_names_the_host_alone_on_the_standard_port(web):
    """The fetch and the One-Click POST reach an address the same way (reading_images._pinned): an https address given
    with :80 is still Host: <name>."""
    import asyncio

    from loam import reading_images
    assert asyncio.run(reading_images.post_one_click("https://weekly.example:80/leave", transport=web.transport, resolve=resolve)) == 200
    assert web.seen[-1].headers["host"] == "weekly.example"


def test_a_newsletter_keeps_its_list_unsubscribe_headers():
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Date"] = f"The Weekly Letter <{WEEKLY}>", "reader@example.org", "Issue 12", format_datetime(NOW)
    msg["List-Unsubscribe"] = "<https://weekly.example/leave?u=42>, <mailto:leave@weekly.example?subject=unsubscribe>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content("<p>This week.</p>", subtype="html")
    got = kind.newsletter(msg.as_bytes(), NOW, NOW)
    assert got.sender == WEEKLY and got.unsubscribe == ONE_CLICK


def test_an_unsubscribe_link_is_found_by_its_words_or_address_https_only():
    assert kind.unsubscribe_link(FOOTER) == "https://digest.example/manage?u=7"
    assert kind.unsubscribe_link('<p><a href="https://x.example/u/unsubscribe/9">Manage</a></p>') == "https://x.example/u/unsubscribe/9"
    assert kind.unsubscribe_link('<p><a href="https://x.example/afmelden">Afmelden</a></p>') == "https://x.example/afmelden"
    assert kind.unsubscribe_link('<p><a href="http://x.example/unsubscribe">Unsubscribe</a></p>') is None
    assert kind.unsubscribe_link('<p><a href="https://x.example/web">View online</a></p>') is None


# --- The list and a newsletter's name -----------------------------------------------------------------------------------


def test_newsletters_are_listed_by_sender_newest_first_with_counts_and_the_newest_from_name(owner, conn):
    issue(conn, WEEKLY, "Issue 11", hours=30, author="Weekly")
    issue(conn, WEEKLY, "Issue 12", hours=5, author="The Weekly Letter")
    old = issue(conn, DIGEST, "Digest 1", hours=50, author="Design Digest")
    issue(conn, DIGEST, "A page", hours=1, category="article")  # not mail: not a newsletter's issue
    assert owner.patch(f"{UI}/reading/documents/{old}", json={"location": "archive"}).status_code == 200
    got = owner.get(NEWS).json()["newsletters"]
    assert [n["sender"] for n in got] == [WEEKLY, DIGEST]
    weekly, digest = got
    assert weekly | {"last_at": None, "first_at": None} == {
        "sender": WEEKLY, "name": "The Weekly Letter", "named": False, "from_name": "The Weekly Letter", "documents": 2, "unread": 2,
        "inbox": 2, "last_at": None, "first_at": None, "unsubscribed_at": None, "unsubscribed_by": None, "since_unsubscribed": 0}
    assert (digest["documents"], digest["inbox"], digest["unread"]) == (1, 0, 0)  # archived: not in the Inbox, not unread


def test_a_newsletter_renamed_shows_its_name_in_the_list_and_on_its_issues_and_null_gives_its_from_name_back(owner, conn):
    doc = issue(conn, WEEKLY, "Issue 12", hours=5, author="The Weekly Letter")
    r = owner.patch(f"{NEWS}/{WEEKLY}", json={"name": "  Weekly  "})
    assert r.status_code == 200, r.text
    assert (r.json()["name"], r.json()["named"]) == ("Weekly", True)
    shown = {d["id"]: d for d in owner.get(f"{UI}/reading/documents").json()["documents"]}
    assert shown[doc]["newsletter"] == "Weekly" and shown[doc]["sender"] == WEEKLY
    assert owner.get(f"{UI}/reading/documents/{doc}").json()["newsletter"] == "Weekly"  # the article's byline too
    assert owner.patch(f"{NEWS}/{WEEKLY.upper()}", json={"name": None}).json()["name"] == "The Weekly Letter"  # any case
    assert owner.get(f"{UI}/reading/documents").json()["documents"][0]["newsletter"] is None


def test_a_sender_with_no_issue_is_404_and_a_bad_body_422(owner, conn):
    issue(conn, WEEKLY, "Issue 12", hours=5)
    assert owner.get(f"{NEWS}/nobody@nowhere.example").status_code == 404
    assert owner.post(f"{NEWS}/nobody@nowhere.example/unsubscribe").status_code == 404
    assert owner.patch(f"{NEWS}/{WEEKLY}", json={"name": ""}).status_code == 422
    assert owner.patch(f"{NEWS}/{WEEKLY}", json={"unsubscribed": True}).status_code == 422  # how, then
    assert owner.patch(f"{NEWS}/{WEEKLY}", json={"unsubscribed": True, "how": "one_click"}).status_code == 422  # only loam records that
    assert owner.patch(f"{NEWS}/{WEEKLY}", json={"sender": "x"}).status_code == 422


def test_agents_see_a_documents_sender_and_its_newsletters_name(app, owner, conn, mint):
    """On purpose (docs/API.md): an agent with reading reads a newsletter's issue with its From address and the name you
    gave it, as the Reader shows it; the newsletters themselves, and unsubscribing, are yours alone."""
    doc = issue(conn, WEEKLY, "Issue 12", hours=5, author="The Weekly Letter")
    owner.patch(f"{NEWS}/{WEEKLY}", json={"name": "Weekly"})
    agent = bearer(app, mint("assistant", "read", "reading")["token"])
    listed_ = {d["id"]: d for d in agent.get(f"{API}/reading/documents").json()["documents"]}
    assert (listed_[doc]["sender"], listed_[doc]["newsletter"]) == (WEEKLY, "Weekly")
    one = agent.get(f"{API}/reading/documents/{doc}").json()
    assert (one["sender"], one["newsletter"]) == (WEEKLY, "Weekly")


def test_newsletters_are_yours_alone(app, owner, conn, mint):
    issue(conn, WEEKLY, "Issue 12", hours=5)
    agent = bearer(app, mint("assistant", "read", "reading")["token"])
    assert agent.get(f"{API}/reading/newsletters").status_code in (404, 405)
    assert agent.post(f"{API}/reading/newsletters/{WEEKLY}/unsubscribe").status_code in (404, 405)


def test_a_newsletters_issues_and_the_pages_you_saved_are_listed_from_the_inbox_and_archive(owner, conn):
    a = issue(conn, WEEKLY, "Issue 11", hours=30)
    b = issue(conn, WEEKLY, "Issue 12", hours=5)
    page = reading.add_document(conn, NOW, saved_at=NOW - timedelta(hours=2), title="A page", html="<p>Text.</p>", url="https://a.example/p")
    reading.add_document(conn, NOW, title="A feed's entry", html="<p>Text.</p>", url="https://a.example/e", feed_id=7)
    owner.patch(f"{UI}/reading/documents/{a}", json={"location": "archive"})
    assert [d["id"] for d in owner.get(f"{UI}/reading/documents", params={"sender": WEEKLY}).json()["documents"]] == [b]  # the Inbox's
    assert [d["id"] for d in owner.get(f"{UI}/reading/documents", params={"sender": WEEKLY, "anywhere": True}).json()["documents"]] == [b, a]
    assert [d["id"] for d in owner.get(f"{UI}/reading/documents", params={"saved": True, "anywhere": True}).json()["documents"]] == [page]
    assert [d["id"] for d in owner.get(f"{UI}/reading/documents", params={"feed": 7, "anywhere": True}).json()["documents"]] != []


# --- Unsubscribing --------------------------------------------------------------------------------------------------------


def test_one_click_is_posted_by_loam_with_nothing_of_yours_and_recorded(owner, conn, web):
    issue(conn, WEEKLY, "Issue 11", hours=30, unsubscribe=ONE_CLICK | {"https": "https://weekly.example/old"})
    issue(conn, WEEKLY, "Issue 12", hours=5, unsubscribe=ONE_CLICK)
    r = owner.post(f"{NEWS}/{WEEKLY}/unsubscribe")
    assert r.status_code == 200, r.text
    got = r.json()
    assert (got["unsubscribed"], got["how"], got["newsletter"]["unsubscribed_by"]) == (True, "one_click", "one_click")
    assert got["newsletter"]["unsubscribed_at"]
    [req] = web.seen
    assert (req.method, req.url.path, req.url.params["u"], req.content) == ("POST", "/leave", "42", b"List-Unsubscribe=One-Click")  # the newest issue's
    assert req.headers["host"] == "weekly.example" and req.headers["content-type"] == "application/x-www-form-urlencoded"
    assert not {"cookie", "authorization", "referer"} & set(req.headers)
    # An issue that comes after it all the same comes in, and the newsletter says so.
    later = issue(conn, WEEKLY, "Issue 13", hours=-1)
    assert later and listed(owner)[WEEKLY]["since_unsubscribed"] == 1


@pytest.mark.parametrize("answer, why", [(httpx.Response(500), "HTTP 500"), (httpx.Response(302, headers={"Location": "/page"}), "a page to open")])
def test_one_click_that_fails_hands_you_the_link_and_records_nothing(owner, conn, web, answer, why):
    issue(conn, WEEKLY, "Issue 12", hours=5, unsubscribe=ONE_CLICK)
    web.answer = answer
    got = owner.post(f"{NEWS}/{WEEKLY}/unsubscribe").json()
    assert (got["unsubscribed"], got["how"], got["open"]) == (False, "link", ONE_CLICK["https"])
    assert why in got["reason"] and got["newsletter"]["unsubscribed_at"] is None


def test_one_click_to_an_address_that_isnt_public_is_never_sent(owner, conn, web):
    issue(conn, WEEKLY, "Issue 12", hours=5, unsubscribe=ONE_CLICK | {"https": "https://inside.weekly.example/leave"})
    got = owner.post(f"{NEWS}/{WEEKLY}/unsubscribe").json()
    assert got["unsubscribed"] is False and "not a public address" in got["reason"] and not web.seen


def test_a_link_or_a_mailto_is_yours_to_open_and_you_say_when_its_done(owner, conn, web):
    issue(conn, WEEKLY, "Issue 12", hours=5, unsubscribe={"https": "https://weekly.example/manage", "mailto": None, "one_click": False})
    issue(conn, DIGEST, "Digest 3", hours=4, unsubscribe={"https": None, "mailto": "mailto:out@digest.example", "one_click": False})
    link = owner.post(f"{NEWS}/{WEEKLY}/unsubscribe").json()
    mail = owner.post(f"{NEWS}/{DIGEST}/unsubscribe").json()
    assert (link["how"], link["open"], link["reason"]) == ("link", "https://weekly.example/manage", None)
    assert (mail["how"], mail["open"]) == ("mailto", "mailto:out@digest.example")
    assert not web.seen  # nothing sent: yours to open
    done = owner.patch(f"{NEWS}/{WEEKLY}", json={"unsubscribed": True, "how": "link"}).json()
    assert done["unsubscribed_by"] == "link" and done["unsubscribed_at"]
    again = owner.patch(f"{NEWS}/{WEEKLY}", json={"unsubscribed": False}).json()
    assert again["unsubscribed_at"] is None and again["unsubscribed_by"] is None


def test_an_issue_from_before_the_headers_were_kept_gives_the_link_in_its_text(owner, conn, web):
    issue(conn, DIGEST, "Digest 3", hours=4, html=FOOTER)
    got = owner.get(f"{NEWS}/{DIGEST}").json()["unsubscribe"]
    assert got == {"how": "link", "url": "https://digest.example/manage?u=7", "mailto": None, "found": True}
    r = owner.post(f"{NEWS}/{DIGEST}/unsubscribe").json()
    assert (r["unsubscribed"], r["open"], r["found"]) == (False, "https://digest.example/manage?u=7", True)


def test_no_way_found_says_so(owner, conn, web):
    issue(conn, DIGEST, "Digest 3", hours=4, html="<p>No footer.</p>")
    r = owner.post(f"{NEWS}/{DIGEST}/unsubscribe")
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_way"
