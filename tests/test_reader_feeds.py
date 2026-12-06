"""Feeds (ADR 0029): RSS 2.0, RSS 1.0 and Atom feeds you follow become documents in loam's own library, each
entry once; the latest 10 when you subscribe, then only new ones. Fetched politely (a conditional GET, backoff, a 429's
Retry-After) through the Reader images' fetch (public addresses only, redirects checked, caps), parsed so no XML bomb or
external entity is expanded. A fake feed server (httpx.MockTransport) and the image tests' fake resolver stand in for the
internet. Only your session manages feeds; nothing they bring wakes anyone."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from test_mcp import bearer
from test_reading_images import DNS, resolve
from loam import briefing, db, reader_feeds, reading_images
from loam.integrations import core, engine, store
from loam.integrations import reader_feeds as kind

UI, API = "/ui/api", "/api/v1"
FEEDS = f"{UI}/reading/feeds"
NOW = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)


def rfc822(when: datetime) -> str:
    return when.strftime("%a, %d %b %Y %H:%M:%S +0000")


def rss2(n: int = 3, *, title: str = "Café News", start: datetime = NOW, content: bool = True) -> bytes:
    items = "".join(f"""<item><title>Issue {i} &amp; more</title><link>https://news.example/p/{i}</link>
      <guid isPermaLink="false">cafe-{i}</guid><pubDate>{rfc822(start - timedelta(hours=i))}</pubDate><dc:creator>Ana Novak</dc:creator>
      <description>&lt;p&gt;Summary {i}&lt;/p&gt;</description>
      {f'<content:encoded><![CDATA[<p onclick="x()">The full issue {i}, @assistant.</p><script>steal()</script><img src="https://news.example/i{i}.png" alt="i">]]></content:encoded>' if content else ''}
    </item>""" for i in range(n))
    return f"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"
      xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>{title}</title><link>https://news.example/</link>{items}</channel></rss>""".encode()


RSS1 = b"""<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
  xmlns:dc="http://purl.org/dc/elements/1.1/"><channel rdf:about="https://old.example/"><title>Old School</title><link>https://old.example/</link></channel>
  <item rdf:about="https://old.example/a"><title>An RDF item</title><link>https://old.example/a</link><description>It reads &lt;b&gt;fine&lt;/b&gt;.</description>
  <dc:creator>Bo</dc:creator><dc:date>2026-10-30T10:00:00Z</dc:date></item></rdf:RDF>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://blog.example/">
  <title>A Blog</title><link href="/" rel="alternate" type="text/html"/><link href="/atom.xml" rel="self"/><author><name>Cy</name></author>
  <entry><title type="html">Hello &amp;amp; welcome</title><id>tag:blog.example,2026:1</id><link href="posts/1"/>
    <published>2026-10-30T08:00:00+02:00</published><content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>Atom <em>body</em>.</p></div></content></entry>
  <entry><title>Plain</title><id>tag:blog.example,2026:2</id><link rel="alternate" href="https://blog.example/posts/2"/>
    <updated>2026-10-29T08:00:00Z</updated><content type="text">Line one.

Line two &lt;not a tag&gt;.</content></entry></feed>"""

SITE = """<html><head><title>News</title><link rel="alternate" type="application/rss+xml" title="Café News" href="/feed.xml"></head><body></body></html>""".encode()
ARTICLE = ("<html><head><title>Page 0</title></head><body><article><p>" + "The linked page's own words, long enough to read. " * 12
           + "</p></article></body></html>").encode()


class Server:
    """Feeds and pages by (host, path): what loam asked for, with which headers."""

    def __init__(self):
        self.pages: dict = {("news.example", "/feed.xml"): (200, {"Content-Type": "application/rss+xml", "ETag": '"v1"'}, rss2())}
        self.seen: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        page = self.pages.get((request.headers["host"], request.url.path))
        if page is None:
            return httpx.Response(404)
        if callable(page):
            return page(request)
        status, headers, body = page
        if headers.get("ETag") and request.headers.get("if-none-match") == headers["ETag"]:
            return httpx.Response(304, headers={"ETag": headers["ETag"]})
        return httpx.Response(status, headers=headers, content=body)

    def asked(self, path: str) -> list[httpx.Request]:
        return [r for r in self.seen if r.url.path == path]


@pytest.fixture
def web(app, monkeypatch):
    s = Server()
    for host in ("news.example", "old.example", "blog.example", "site.example"):
        monkeypatch.setitem(DNS, host, ["93.184.216.34"])
    env = app.state.integrations
    env.web_transport, env.web_resolve = s.transport, resolve
    clock = {"now": NOW}
    env.clock = lambda: clock["now"]
    s.clock = clock
    # A run the API starts runs here and now, so each test sees it done: the scheduler's background task is the same call.
    monkeypatch.setattr(reader_feeds, "_start", lambda request, iid: bool(engine.run_integration(request.app.state.integrations, iid, "manual")))
    return s


@pytest.fixture
def conn(settings, app):
    with closing(db.connect(settings.db_path)) as c:
        yield c


def follow(owner, url: str = "https://news.example/feed.xml") -> dict:
    r = owner.post(FEEDS, json={"url": url})
    assert r.status_code == 201, r.text
    return r.json()


def feeds(owner) -> list[dict]:
    return owner.get(FEEDS).json()["feeds"]


def documents(owner, **params) -> list[dict]:
    return owner.get(f"{UI}/reading/documents", params=params).json()["documents"]


def run(app, conn) -> engine.RunResult:
    iid = conn.execute("SELECT id FROM integration WHERE kind = 'reader-feeds'").fetchone()[0]
    result = engine.run_integration(app.state.integrations, iid, "schedule")
    assert result is not None
    return result


def later(web, hours: float) -> None:
    web.clock["now"] += timedelta(hours=hours)


# --- parsing ------------------------------------------------------------------------------------------------------------


def test_rss2_rss1_and_atom_are_read_with_title_author_time_link_and_text():
    feed = kind.parse(rss2(2), "https://news.example/feed.xml")
    assert (feed.title, feed.site) == ("Café News", "https://news.example/")
    e = feed.entries[0]
    assert (e.title, e.link, e.author, e.published) == ("Issue 0 & more", "https://news.example/p/0", "Ana Novak", NOW)
    assert "The full issue 0" in e.content and e.summary == "<p>Summary 0</p>"
    assert e.key == kind.entry_key("cafe-0", None, "", None)

    old = kind.parse(RSS1, "https://old.example/rss")
    [a] = old.entries
    assert (old.title, a.title, a.link, a.author, a.published) == ("Old School", "An RDF item", "https://old.example/a", "Bo", datetime(2026, 10, 30, 10, tzinfo=UTC))
    assert a.content == "" and a.summary == "It reads <b>fine</b>."

    atom = kind.parse(ATOM, "https://blog.example/atom.xml")
    one, two = atom.entries
    assert (atom.title, atom.site) == ("A Blog", "https://blog.example/")
    assert (one.title, one.link, one.author, one.published) == ("Hello & welcome", "https://blog.example/posts/1", "Cy", datetime(2026, 10, 30, 6, tzinfo=UTC))
    assert "<em>body</em>" in one.content and "Atom" in one.content
    assert two.content == "<p>Line one.</p><p>Line two &lt;not a tag&gt;.</p>" and two.published == datetime(2026, 10, 29, 8, tzinfo=UTC)


@pytest.mark.parametrize("body", [
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;"><!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
    b'<rss><channel><title>&c;</title></channel></rss>',  # a billion laughs, small
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><rss><channel><title>&x;</title></channel></rss>',
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY % p SYSTEM "http://169.254.169.254/x"> %p;]><rss/>',
    b"<html><body>not a feed</body></html>",
    b"<rss><channel><title>broken",
])
def test_an_xml_bomb_an_external_entity_or_not_a_feed_is_refused(body):
    with pytest.raises(kind.NotAFeed):
        kind.parse(body, "https://news.example/feed.xml")


# --- following a feed --------------------------------------------------------------------------------------------------


def test_a_feed_becomes_documents_sanitised_marked_with_its_feed_and_filterable(owner, web, conn):
    feed = follow(owner)
    assert (feed["name"], feed["url"], feed["enabled"]) == ("Café News", "https://news.example/feed.xml", True)
    [listed] = feeds(owner)
    assert (listed["health"], listed["documents"], listed["site"]) == ("ok", 3, "https://news.example/")
    docs = documents(owner)
    assert [d["title"] for d in docs] == ["Issue 0 & more", "Issue 1 & more", "Issue 2 & more"]  # newest first
    d = docs[0]
    assert (d["author"], d["site_name"], d["url"], d["category"], d["feed_id"], d["location"]) == \
        ("Ana Novak", "Café News", "https://news.example/p/0", "rss", feed["id"], "new")
    assert d["published_date"] == NOW.isoformat() and d["summary"] == "Summary 0"
    text = owner.get(f"{UI}/reading/documents/{d['id']}").json()["html"]
    assert "The full issue 0" in text and "steal" not in text and "onclick" not in text and "/ui/api/reading/images/" in text
    assert documents(owner, feed=feed["id"]) == docs and documents(owner, feed=feed["id"] + 1) == []
    assert conn.execute("SELECT COUNT(*) FROM inbox_item").fetchone()[0] == 0  # "@assistant" in a feed is its author's: no one is woken


def test_a_second_fetch_makes_no_duplicate_and_an_unchanged_feed_makes_no_work(owner, web, conn):
    follow(owner)
    later(web, 2)
    run(app_of(owner), conn)
    feed_asks = web.asked("/feed.xml")  # finding it when you added it, its first fetch, and now
    assert len(feed_asks) == 3 and "if-none-match" not in feed_asks[1].headers and feed_asks[2].headers["if-none-match"] == '"v1"'  # a conditional GET: 304
    assert len(documents(owner)) == 3
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml", "ETag": '"v2"'}, rss2(4, start=NOW + timedelta(hours=1)))
    later(web, 2)
    run(app_of(owner), conn)  # one new entry, saved now (cafe-0 with a changed time is the same entry: no second document)
    assert [d["title"] for d in documents(owner)] == ["Issue 3 & more", "Issue 0 & more", "Issue 1 & more", "Issue 2 & more"]
    assert feeds(owner)[0]["documents"] == 4


def app_of(owner):
    return owner.app


def test_subscribing_brings_only_the_latest_10_then_only_new_ones(owner, web, conn):
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, rss2(25))
    follow(owner)
    titles = [d["title"] for d in documents(owner)]
    assert titles == [f"Issue {i} & more" for i in range(10)]
    assert tuple(conn.execute("SELECT COUNT(*), COUNT(document_id) FROM reader_feed_entry").fetchone()) == (25, 10)
    later(web, 2)
    run(owner.app, conn)
    assert len(documents(owner)) == 10  # the older 15 never come


def test_a_document_you_deleted_doesnt_come_back(owner, web, conn):
    follow(owner)
    doc = documents(owner)[0]
    assert owner.delete(f"{UI}/reading/documents/{doc['id']}").status_code == 204
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml", "ETag": '"v2"'}, rss2())
    later(web, 2)
    run(owner.app, conn)
    assert doc["id"] not in [d["id"] for d in documents(owner)] and len(documents(owner)) == 2


def test_by_a_sites_address_the_feed_it_names_or_a_choice(owner, web):
    web.pages[("site.example", "/")] = (200, {"Content-Type": "text/html"}, SITE.replace(b"/feed.xml", b"https://news.example/feed.xml"))
    feed = follow(owner, "https://site.example/")
    assert feed["url"] == "https://news.example/feed.xml"
    web.pages[("site.example", "/two")] = (200, {"Content-Type": "text/html"}, b'<html><head><link rel="alternate" type="application/atom+xml" href="/a.xml" title="A">'
                                                                              b'<link rel="alternate" type="application/rss+xml" href="/b.xml"></head></html>')
    r = owner.post(FEEDS, json={"url": "https://site.example/two"})
    assert r.status_code == 200 and r.json()["choose"] == [{"url": "https://site.example/a.xml", "title": "A"}, {"url": "https://site.example/b.xml", "title": ""}]
    web.pages[("site.example", "/none")] = (200, {"Content-Type": "text/html"}, b"<html><head><title>x</title></head></html>")
    r = owner.post(FEEDS, json={"url": "https://site.example/none"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_a_feed"
    assert owner.post(FEEDS, json={"url": "https://news.example/feed.xml"}).status_code == 409


def test_rss1_and_atom_feeds_and_a_summary_only_entry_takes_the_pages_text(owner, web):
    web.pages[("old.example", "/rss")] = (200, {"Content-Type": "application/rdf+xml"}, RSS1)
    web.pages[("old.example", "/a")] = (200, {"Content-Type": "text/html"}, ARTICLE)
    web.pages[("blog.example", "/atom.xml")] = (200, {"Content-Type": "application/atom+xml"}, ATOM)
    old = follow(owner, "https://old.example/rss")
    blog = follow(owner, "https://blog.example/atom.xml")
    [rdf] = documents(owner, feed=old["id"])
    assert (rdf["title"], rdf["author"], rdf["site_name"]) == ("An RDF item", "Bo", "Old School")
    assert "The linked page's own words" in owner.get(f"{UI}/reading/documents/{rdf['id']}").json()["html"]  # read as Save reads a page
    assert [d["title"] for d in documents(owner, feed=blog["id"])] == ["Hello & welcome", "Plain"]


@pytest.mark.parametrize("url,why", [
    ("https://inside.example/feed", "not a public address"),
    ("http://127.0.0.1/feed", "not a public address"),
    ("file:///etc/passwd", "not an http(s) address"),
    ("https://news.example:8080/feed", "port 8080"),
])
def test_an_address_loam_doesnt_fetch_is_refused_with_why(owner, web, url, why):
    r = owner.post(FEEDS, json={"url": url})
    assert r.status_code == 422 and why in r.json()["error"]["message"] and web.seen == []


def test_a_redirect_to_a_private_address_an_oversized_or_slow_feed_is_refused(owner, web, monkeypatch):
    web.pages[("news.example", "/away")] = (302, {"Location": "http://10.0.0.5/feed"}, b"")
    web.pages[("news.example", "/big")] = (200, {"Content-Type": "application/rss+xml"}, b"<rss>" + b" " * reader_feeds.FEED_BYTES)
    assert "not a public address" in owner.post(FEEDS, json={"url": "https://news.example/away"}).json()["error"]["message"]
    assert "larger than 5 MB" in owner.post(FEEDS, json={"url": "https://news.example/big"}).json()["error"]["message"]
    monkeypatch.setattr(reading_images, "TOTAL_S", 0.2)

    async def trickle():
        yield b"<rss>"
        import asyncio
        await asyncio.sleep(5)
    web.pages[("news.example", "/slow")] = lambda request: httpx.Response(200, content=trickle())
    r = owner.post(FEEDS, json={"url": "https://news.example/slow"})
    assert r.status_code == 502 and "took longer" in r.json()["error"]["message"]


def test_a_feed_that_fails_backs_off_honours_retry_after_and_recovers(owner, web, conn):
    feed = follow(owner)
    web.pages[("news.example", "/feed.xml")] = (429, {"Retry-After": "7200"}, b"")
    later(web, 2)
    run(owner.app, conn)
    f = feeds(owner)[0]
    assert (f["health"], f["error"]) == ("failing", "HTTP 429")
    assert f["next_at"] == store.now_iso(web.clock["now"] + timedelta(hours=2))  # Retry-After beats the first hour's backoff
    asks = len(web.asked("/feed.xml"))
    later(web, 1)
    run(owner.app, conn)
    assert len(web.asked("/feed.xml")) == asks  # not due yet
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, rss2())
    later(web, 1.5)
    run(owner.app, conn)
    assert feeds(owner)[0]["health"] == "ok" and feeds(owner)[0]["id"] == feed["id"]
    log = [r["message"] for r in conn.execute("SELECT message FROM integration_log ORDER BY id")]
    assert any("Café News: HTTP 429" in (m or "") for m in log)


def test_a_feed_moved_to_a_private_address_needs_you_until_switched_off_and_on(owner, web, conn):
    feed = follow(owner)
    web.pages[("news.example", "/feed.xml")] = (301, {"Location": "http://192.168.1.1/feed"}, b"")
    later(web, 2)
    run(owner.app, conn)
    assert feeds(owner)[0]["health"] == "needs_attention"
    later(web, 48)
    asks = len(web.seen)
    run(owner.app, conn)
    assert len(web.seen) == asks  # never fetched again by itself
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, rss2())
    assert owner.patch(f"{FEEDS}/{feed['id']}", json={"enabled": False}).json()["enabled"] is False
    assert owner.patch(f"{FEEDS}/{feed['id']}", json={"enabled": True}).json()["health"] == "ok"  # tried again at once


def test_rename_switch_off_and_remove_a_feed_keeping_its_documents(owner, web, conn):
    feed = follow(owner)
    assert owner.patch(f"{FEEDS}/{feed['id']}", json={"name": "Coffee"}).json()["name"] == "Coffee"
    assert owner.patch(f"{FEEDS}/{feed['id']}", json={"enabled": False}).status_code == 200
    asks = len(web.seen)
    later(web, 5)
    run(owner.app, conn)
    assert len(web.seen) == asks  # off: not fetched
    assert owner.delete(f"{FEEDS}/{feed['id']}").status_code == 204
    assert feeds(owner) == [] and len(documents(owner)) == 3  # its documents stay
    assert conn.execute("SELECT COUNT(*) FROM reader_feed_entry").fetchone()[0] == 0
    assert owner.patch(f"{FEEDS}/{feed['id']}", json={"name": "x"}).status_code == 404


def test_period_follows_how_often_a_feed_posts():
    entry = lambda age: kind.Entry("k", "t", None, None, NOW - age, "", "")  # noqa: E731
    assert reader_feeds.period((entry(timedelta(hours=3)),), NOW) == timedelta(hours=1)
    assert reader_feeds.period((entry(timedelta(days=5)),), NOW) == timedelta(hours=4)
    assert reader_feeds.period((entry(timedelta(days=40)),), NOW) == timedelta(hours=12)
    assert reader_feeds.period((), NOW) == timedelta(hours=1)
    assert reader_feeds.backoff(1, None) == timedelta(hours=1) and reader_feeds.backoff(6, None) == timedelta(days=1)
    assert reader_feeds.backoff(40, None) == timedelta(days=1) and reader_feeds.backoff(10_000, None) == timedelta(days=1)  # a month of failures


def test_opml_import_and_export_round_trip(owner, web, conn):
    web.pages[("blog.example", "/atom.xml")] = (200, {"Content-Type": "application/atom+xml"}, ATOM)
    opml = """<?xml version="1.0"?><opml version="1.0"><head><title>Reader</title></head><body><outline text="Folder">
      <outline type="rss" text="Café &amp; News" xmlUrl="https://news.example/feed.xml" htmlUrl="https://news.example/"/>
      <outline type="rss" text="" xmlUrl="https://blog.example/atom.xml"/></outline>
      <outline type="rss" text="Local" xmlUrl="javascript:alert(1)"/><outline type="rss" text="Again" xmlUrl="https://news.example/feed.xml"/></body></opml>"""
    r = owner.post(f"{FEEDS}/opml", json={"opml": opml})
    assert r.status_code == 200, r.text
    assert r.json() == {"added": ["https://news.example/feed.xml", "https://blog.example/atom.xml"], "known": ["https://news.example/feed.xml"],
                        "refused": ["javascript:alert(1)"]}
    listed = feeds(owner)
    assert [f["name"] for f in listed] == ["A Blog", "Café & News"]  # the run named the untitled one after its feed
    assert len(documents(owner)) == 5
    out = owner.get(f"{FEEDS}/opml")
    assert out.status_code == 200 and "attachment" in out.headers["content-disposition"]
    for f in listed:
        assert owner.delete(f"{FEEDS}/{f['id']}").status_code == 204
    again = owner.post(f"{FEEDS}/opml", json={"opml": out.text}).json()
    assert sorted(again["added"]) == ["https://blog.example/atom.xml", "https://news.example/feed.xml"] and again["refused"] == []
    assert sorted(f["name"] for f in feeds(owner)) == ["A Blog", "Café & News"]
    bomb = '<?xml version="1.0"?><!DOCTYPE o [<!ENTITY a "x">]><opml><body><outline xmlUrl="&a;"/></body></opml>'
    assert owner.post(f"{FEEDS}/opml", json={"opml": bomb}).status_code == 422


# --- who may ------------------------------------------------------------------------------------------------------------


def test_an_agent_cant_manage_feeds_and_feeds_are_no_source_or_channel(owner, web, app, mint):
    feed = follow(owner)
    assistant = bearer(app, mint("assistant", "read", "write", "reading")["token"])
    for method, path in [("get", "/reading/feeds"), ("post", "/reading/feeds"), ("patch", f"/reading/feeds/{feed['id']}"),
                         ("delete", f"/reading/feeds/{feed['id']}"), ("get", "/reading/feeds/opml"), ("post", "/reading/feeds/opml")]:
        r = getattr(assistant, method)(f"{API}{path}", **({"json": {}} if method in ("post", "patch") else {}))
        assert r.status_code in (404, 405), (method, path, r.status_code)
    assert assistant.get(f"{API}/reading/documents").json()["documents"]  # its documents are the library's, read with Reading
    assert owner.get(f"{UI}/integrations").json()["integrations"] == []  # never in Settings → Sources
    assert "reader-feeds" not in [k["kind"] for k in owner.get(f"{UI}/integrations/kinds").json()["kinds"]]
    assert not core.in_sources(kind.ReaderFeeds) and not core.is_channel(kind.ReaderFeeds)
    r = owner.post(f"{UI}/integrations", json={"kind": "reader-feeds", "name": "x", "permission": "read", "config": {}, "secret_refs": {}})
    assert r.status_code == 422


def deep_atom(depth: int) -> bytes:
    return (b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Deep</title><entry><id>d</id><title>d</title><content type="xhtml">'
            + b"<div>" * depth + b"x" + b"</div>" * depth + b"</content></entry></feed>")


def test_a_feed_nested_too_deeply_fails_alone_and_the_others_still_come_in(owner, web, conn):
    """A hostile feed (xhtml nested past Python's recursion) is that feed's failure, never the run's (review)."""
    with pytest.raises(kind.NotAFeed):
        kind.parse(deep_atom(3000), "https://blog.example/deep.xml")
    web.pages[("blog.example", "/deep.xml")] = (200, {"Content-Type": "application/atom+xml"}, ATOM)
    deep = follow(owner, "https://blog.example/deep.xml")
    web.pages[("blog.example", "/deep.xml")] = (200, {"Content-Type": "application/atom+xml"}, deep_atom(3000))
    follow(owner)
    later(web, 2)
    run(owner.app, conn)
    by = {f["id"]: f for f in feeds(owner)}
    assert by[deep["id"]]["health"] == "failing" and "nested too deeply" in by[deep["id"]]["error"]
    assert len(documents(owner)) == 5  # Café News's 3, and the blog's 2 from before


def test_a_bug_in_one_feed_fails_that_feed_and_the_run_goes_on(owner, web, conn, monkeypatch):
    first, second = follow(owner), None
    web.pages[("blog.example", "/atom.xml")] = (200, {"Content-Type": "application/atom+xml"}, ATOM)
    second = follow(owner, "https://blog.example/atom.xml")
    real = reader_feeds._Run._entries

    def broken(self, source, st, feed, deadline):
        if source["id"] == first["id"]:
            raise RuntimeError("a bug")
        return real(self, source, st, feed, deadline)
    monkeypatch.setattr(reader_feeds._Run, "_entries", broken)
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml", "ETag": '"v3"'}, rss2(4, start=NOW + timedelta(hours=1)))
    web.pages[("blog.example", "/atom.xml")] = (200, {"Content-Type": "application/atom+xml"}, ATOM.replace(b"tag:blog.example,2026:2", b"tag:blog.example,2026:3").replace(b"/posts/2", b"/posts/3"))
    later(web, 2)
    run(owner.app, conn)
    by = {f["id"]: f for f in feeds(owner)}
    assert by[first["id"]]["health"] == "failing" and by[first["id"]]["next_at"] is not None
    assert by[second["id"]]["health"] == "ok" and by[second["id"]]["documents"] == 3


def test_a_feed_removed_and_added_again_brings_no_second_document(owner, web):
    feed = follow(owner)
    assert owner.delete(f"{FEEDS}/{feed['id']}").status_code == 204
    again = follow(owner)
    assert len(documents(owner)) == 3 and documents(owner, feed=again["id"]) == []  # the documents are the first time's


def test_entries_that_share_a_link_are_each_a_document(owner, web, conn):
    """Some feeds link every entry to one page (the site's home, a comic's): each entry is its own document (review)."""
    same = rss2(2).replace(b"https://news.example/p/1", b"https://news.example/p/0")
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, same)
    follow(owner)
    assert len(documents(owner)) == 2
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"},
                                                rss2(3, start=NOW + timedelta(hours=1)).replace(b"https://news.example/p/2", b"https://news.example/p/0"))
    later(web, 2)
    run(owner.app, conn)
    assert len(documents(owner)) == 3


def dated(posts: dict[str, datetime | None]) -> bytes:
    """A feed of one entry per name, at its time (None: an entry that says no time), in the order given."""
    items = "".join(f"""<item><title>{name}</title><link>https://news.example/d/{name}</link><guid isPermaLink="false">{name}</guid>
      {f'<pubDate>{rfc822(when)}</pubDate>' if when else ''}<description>{name}.</description></item>""" for name, when in posts.items())
    return f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Café News</title><link>https://news.example/</link>{items}</channel></rss>""".encode()


def test_a_new_feeds_backfill_is_saved_when_it_was_published_and_later_posts_when_they_came_in(owner, web, conn):
    """Following a feed brings its latest 10 in at their own times, as if followed all along: the Reader lists them
    by their dates, and the briefing's Reader for today holds none of them. A post a later fetch brings is saved when it
    came in, whatever its date, so one published before a briefing and fetched after it still reaches the next."""
    month = {f"Post {i}": NOW - timedelta(days=2 + 3 * i) for i in range(10)}  # a month of posts, the newest two days old
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, dated(month))
    follow(owner)
    docs = documents(owner)
    assert [d["title"] for d in docs] == list(month)
    assert [datetime.fromisoformat(d["saved_at"]) for d in docs] == list(month.values())
    assert briefing.emails(conn, NOW - timedelta(days=1), NOW + timedelta(hours=1)) == []
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, dated({"Late": NOW - timedelta(hours=1), **month}))
    later(web, 5)  # due again: it posts every few days
    run(owner.app, conn)
    [late] = [d for d in documents(owner) if d["title"] == "Late"]
    assert datetime.fromisoformat(late["saved_at"]) == NOW + timedelta(hours=5)  # fetched after a briefing at NOW: in the next one
    assert [e["title"] for e in briefing.emails(conn, NOW, NOW + timedelta(hours=6))] == ["Late"]


def test_a_post_dated_in_the_future_is_saved_now_and_one_undated_when_it_came_in(owner, web, conn):
    """On subscribing, a post dated ahead is saved no later than now; one that says no time, when it came in."""
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, dated({"Ahead": NOW + timedelta(days=3), "Undated": None}))
    follow(owner)
    assert {d["title"]: datetime.fromisoformat(d["saved_at"]) for d in documents(owner)} == {"Ahead": NOW, "Undated": NOW}


def test_a_backfill_cut_short_goes_on_as_one_and_a_feed_from_before_669_counts_as_backfilled(owner, web, conn, monkeypatch):
    """A first fetch the run's budget cuts short (as an OPML import may) is still the backfill on the next run: every
    post keeps its own time. A feed followed before an earlier change (no `backfilled` in its state) is backfilled once it has any."""
    month = {f"Post {i}": NOW - timedelta(days=2 + 3 * i) for i in range(10)}
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, dated(month))
    monkeypatch.setattr(reader_feeds, "RUN_BUDGET", -1)  # out of time after its first entry
    follow(owner)
    assert len(documents(owner)) == 1
    monkeypatch.setattr(reader_feeds, "RUN_BUDGET", 60.0)
    later(web, 1)
    run(owner.app, conn)
    assert {d["title"]: datetime.fromisoformat(d["saved_at"]) for d in documents(owner)} == month
    where = "WHERE remote_id = 'https://news.example/feed.xml'"
    cursor = json.loads(conn.execute(f"SELECT cursor FROM integration_source {where}").fetchone()[0])
    assert cursor["backfilled"] is True
    del cursor["backfilled"]
    with db.write(conn):
        conn.execute(f"UPDATE integration_source SET cursor = ? {where}", (json.dumps(cursor),))
    web.pages[("news.example", "/feed.xml")] = (200, {"Content-Type": "application/rss+xml"}, dated({"Late": NOW - timedelta(days=1), **month}))
    later(web, 5)
    run(owner.app, conn)
    [late] = [d for d in documents(owner) if d["title"] == "Late"]
    assert datetime.fromisoformat(late["saved_at"]) == NOW + timedelta(hours=6)
