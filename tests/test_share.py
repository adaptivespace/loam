"""Public share links (ADR 0015): a Reader article and its highlighted passages at /s/<token>, without a login, for
14 days; never a note, an id or anything else of loam. Expired, revoked and unknown links answer one 404; a rate limit
per address and per link; the page's headers; your routes to make, list and revoke links; a link goes with its document.
A vault's note (ADR 0015 § Notes): the same page from the link's copy alone, never its frontmatter, path, vault or
another note; its images only the link's own copies; it goes with the note's item and hides with its vault."""

import dataclasses
import hashlib
import html as stdhtml
import json
import re
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import Response
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from conftest import BASE
from detached import ARTICLE, HL, NEWS, R, SLOW, conn, keys, lib  # noqa: F401  (fixtures)
from fake_vault import VaultRemote, git
from test_integrations import INT, sync
from test_mcp import bearer
from test_notes import connect
from test_reading_images import fake_web, web  # noqa: F401  (fixtures)
from loam import agents, auth, db, notes, share
from loam.integrations import html, library, store

pytestmark = pytest.mark.usefixtures("fake_web")  # sharing fetches the article's images: from the fake web, never the network
PASSAGE = "The first rule is to choose."  # the fixture's highlight, with the note "key idea"


@pytest.fixture
def anon(app):
    """Someone the link was sent to: another browser, no cookie, no CSRF token."""
    with TestClient(app, base_url=BASE) as c:
        yield c


@pytest.fixture
def clock(monkeypatch):
    """share._now, movable: clock.at(timedelta) is that long after the first link was made."""
    start = share._now()

    class Clock:
        now = start

        def at(self, delta: timedelta) -> None:
            self.now = start + delta

    c = Clock()
    monkeypatch.setattr(share, "_now", lambda: c.now)
    return c


def make(owner, doc=SLOW, **body) -> dict:
    res = owner.post(f"{R}/documents/{doc}/shares", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def path_of(made: dict) -> str:
    return made["path"].split("#")[0]


def listed(page: str) -> list[str]:
    """The passages in the page's Highlighted list, after the text."""
    after = page.split('<footer id="highlights">')[1] if '<footer id="highlights">' in page else ""
    return [re.sub(r"<[^>]*>", "", q) for q in re.findall(r"<blockquote[^>]*>(.*?)</blockquote>", after)]


# --- what the page shows ---------------------------------------------------------------------------------------------


def test_a_fresh_link_shows_title_author_text_and_highlighted_passages(owner, lib, anon):
    made = make(owner)
    assert made["path"].startswith("/s/") and len(path_of(made)) == len("/s/") + 43 and "#" not in made["path"]
    res = anon.get(made["path"])
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "text/html; charset=utf-8"
    page = res.text
    assert "<title>Slow reading is a skill</title>" in page and "<h1>Slow reading is a skill</h1>" in page
    assert "Ana Example · example.org" in page
    assert f'<a href="https://example.org/{SLOW}" rel="noopener noreferrer">Read the original</a>' in page  # names and links the original
    assert "You cannot read everything" in page and "<em>decision</em>" in page
    assert f'<mark id="{share.anchor(PASSAGE)}">{PASSAGE}</mark>' in page  # marked in the text, as the Reader marks it
    assert listed(page) == [PASSAGE] and f'<a class="mark" href="#{share.anchor(PASSAGE)}">{PASSAGE}</a>' in page  # and listed after it


def test_a_first_heading_that_only_repeats_the_title_goes(owner, lib, anon, conn):
    made = make(owner)
    assert "<h1>Slow reading</h1>" in anon.get(made["path"]).text  # another title: kept
    with conn:
        conn.execute("UPDATE item SET title = 'Slow  READING' WHERE remote_key = ?", (f"doc:{SLOW}",))
    page = anon.get(made["path"]).text
    assert page.count("<h1>") == 1 and "<h1>Slow  READING</h1>" in page


def test_a_note_never_shows(owner, lib, anon):
    mine = owner.post(f"{R}/documents/{SLOW}/highlights", json={"content": "Most of what arrives deserves a glance",
                                                                 "notes": "my private thought about Ana"})
    assert mine.status_code == 201, mine.text
    page = anon.get(make(owner)["path"]).text
    assert "Most of what arrives deserves a glance" in listed(page)
    assert "my private thought" not in page
    assert "key idea" not in page  # the fixture highlight's note


def test_a_link_from_a_highlight_opens_the_page_at_that_passage(owner, lib, anon, conn):
    made = make(owner, highlight_id=HL)
    assert made["path"].endswith(f"#{share.anchor(PASSAGE)}")
    page = anon.get(path_of(made)).text
    assert page.count(f'id="{share.anchor(PASSAGE)}"') == 1 and f'<mark id="{share.anchor(PASSAGE)}">' in page  # in the text
    assert owner.post(f"{R}/documents/{NEWS}/shares", json={"highlight_id": HL}).status_code == 404  # not that document's
    assert owner.post(f"{R}/documents/{SLOW}/shares", json={"highlight_id": "01knowhere000000000000000"}).status_code == 404


def test_a_passage_the_copy_does_not_have_is_listed_with_its_anchor(owner, lib, anon, conn):
    with conn:
        row = conn.execute("SELECT id, data_json FROM item WHERE remote_key = ?", (f"hl:{HL}",)).fetchone()
        conn.execute("UPDATE item SET data_json = ? WHERE id = ?", (json.dumps(json.loads(row["data_json"]) | {"content": "Not in this text."}), row["id"]))
    page = anon.get(path_of(make(owner))).text
    assert "<mark" not in page and f'<blockquote id="{share.anchor("Not in this text.")}">Not in this text.</blockquote>' in page


def test_the_page_reads_as_the_reader_does_light_or_dark_without_a_script(owner, lib, anon, tmp_path):
    """The Reader's paper, serif and reading sizes (its tokens in web/src/app.css, the same values here), the fades at
    the edges and the gold progress line, and a light/dark switch bottom right: all in the stylesheet, no script."""
    app_css = (Path(__file__).resolve().parents[1] / "web/src/app.css").read_text()

    def tokens(css: str) -> dict[str, str]:
        return {k: " ".join(v.split()) for k, v in re.findall(r"(--[\w-]+):\s*([^;]+);", css)}

    def block(start: str) -> dict[str, str]:
        at = app_css.index(start)
        return tokens(app_css[at:app_css.index("\n}\n", at)])

    light, dark = block(":root {"), block(":root[data-theme='dark'] {")
    ours = {k: v for k, v in tokens(share.LIGHT).items() if k not in ("--moon", "--sun")}
    assert ours == {k: light[k] for k in ours}
    assert {k: v for k, v in tokens(share.DARK).items() if k not in ("--moon", "--sun")} == {k: dark[k] for k in tokens(share.DARK) if k in dark}
    assert set(tokens(share.DARK)) - {"--moon", "--sun"} == {k for k in ours if k in dark}  # every dark one the page uses
    phone = re.search(r"@media \(max-width: 760px\) \{\s*(:root \{[^}]*\})", app_css)[1]
    assert f"@media (max-width: 760px) {{ {phone} }}" in share.CSS

    page = anon.get(path_of(make(owner))).text
    assert '<input type="checkbox" id="theme" class="theme" autocomplete="off" aria-label="Switch between light and dark">' in page
    assert '<label for="theme" class="toggle"' in page and '<div class="bar" aria-hidden="true"></div>' in page
    assert "<script" not in page
    # Linked by a hash of the stylesheet: a browser holding the one from before a deploy takes the new one.
    linked = re.search(r'<link rel="stylesheet" href="(/s/share\.css\?v=[0-9a-f]{12})">', page)[1]
    assert linked == share.stylesheet_url(None)  # the tests' app has no built SPA
    res = anon.get(linked)
    css = res.text
    assert linked.endswith("=" + hashlib.sha256(css.encode()).hexdigest()[:12]) and ".body mark { background: var(--paper-mark)" in css
    assert res.headers["cache-control"] == "public, max-age=3600"
    assert f'<link rel="stylesheet" href="{linked}">' in anon.get("/s/" + "D" * 43).text  # the 404 too
    other = anon.get("/s/share.css?v=000000000000")  # another stylesheet's address: this one, not to be kept there
    assert other.text == css and other.headers["cache-control"] == "private, no-store"
    assert ":root:has(.theme:checked)" in css and "animation-timeline: scroll(root block)" in css and "body::after" in css

    # The serif from the built SPA's copies, by their hashed names; without a build, the system's serif.
    (tmp_path / "assets").mkdir()
    for name in ("eb-garamond-latin-400-normal-Ab1.woff2", "eb-garamond-latin-600-normal-Cd2.woff2", "eb-garamond-latin-400-normal-Ab1.woff",
                 "eb-garamond-latin-500-normal-x) ;.woff2"):  # a name that can't go into url() as it is: left out
        (tmp_path / "assets" / name).write_bytes(b"font")
    faces = share.stylesheet_text(tmp_path)
    assert faces.count("@font-face") == 2 and "url(/assets/eb-garamond-latin-400-normal-Ab1.woff2)" in faces and "font-weight: 600" in faces
    assert share.stylesheet_text(None) == share.CSS
    assert share.stylesheet_url(tmp_path) != share.stylesheet_url(None)  # another stylesheet, another address


# --- marked in the text, as the Reader marks them -------------------------------------------------------------------------


def marked(markup: str, *passages: str) -> tuple[str, set[str]]:
    return html.with_marks(markup, {p: f"h-{i}" for i, p in enumerate(passages)})


def test_a_passage_is_marked_across_inline_tags_and_blocks_whitespace_aside():
    assert marked("<p>One <em>two</em>  three.</p>", "One two three.") == (
        '<p><mark id="h-0">One </mark><em><mark>two</mark></em><mark>  three.</mark></p>', {"h-0"})
    # Across paragraphs and a <br>: the break reads as a space; the markup between the blocks stays unmarked text.
    assert marked("<p>The end.</p>\n<p>A start.<br>And more.</p>", "end. A start. And")[0] == (
        '<p>The <mark id="h-0">end.</mark></p><mark>\n</mark><p><mark>A start.</mark><br><mark>And</mark> more.</p>')
    # In a list or a table, the whitespace between items is no text, and gets no mark.
    out, _ = marked("<ul>\n<li>first</li>\n<li>second</li>\n</ul>", "first second")
    assert out == '<ul>\n<li><mark id="h-0">first</mark></li>\n<li><mark>second</mark></li>\n</ul>'


def test_marks_keep_the_text_as_it_was_and_add_nothing_else():
    markup = '<p>Fish &amp; chips &lt;3 <a href="https://ok.example/?a=1&amp;b=2" rel="noopener noreferrer">here</a></p><img src="/s/x/i/0" alt="a &quot;b&quot;">'
    assert marked(markup) == (markup, set())  # nothing to mark: the markup back as it came
    assert marked(markup, "Fish & chips <3 here")[0] == (
        '<p><mark id="h-0">Fish &amp; chips &lt;3 </mark><a href="https://ok.example/?a=1&amp;b=2" rel="noopener noreferrer"><mark>here</mark></a></p>'
        '<img src="/s/x/i/0" alt="a &quot;b&quot;">')


def test_passages_found_first_overlapping_missing_or_twice():
    # The first place, as the Reader's locate without a hint: the second "Say it once." isn't marked.
    out, placed = marked("<p>Say it once. Say it once. Then stop.</p>", "Say it once.", "once. Then", "Not here.", "Say  it once.")
    assert out == '<p><mark id="h-0">Say it once.</mark> Say it <mark id="h-1">once. Then</mark> stop.</p>'
    assert placed == {"h-0", "h-1"}  # one not in the text, and one starting where another is marked, go to the list
    # Overlapping passages share their marks, each with its id.
    assert marked("<p>Say it once. Then stop.</p>", "Say it once.", "once. Then") == (
        '<p><mark id="h-0">Say it </mark><mark id="h-1">once.</mark><mark> Then</mark> stop.</p>', {"h-0", "h-1"})
    assert html.with_marks("<p>Twice.</p>", {"Twice.": "h-a", " Twice. ": "h-a"}) == ('<p><mark id="h-a">Twice.</mark></p>', {"h-a"})
    assert marked("<p>Unclosed <em>markup", "Unclosed markup")[1] == {"h-0"}


def test_two_passages_starting_together_are_both_marked_and_the_second_listed_with_its_anchor():
    for passages, first in ((("Say it", "Say it once. Then"), "h-0"), (("Say it once. Then", "Say it"), "h-0")):
        out, placed = marked("<p>Say it once. Then stop.</p>", *passages)
        assert out == f'<p><mark id="{first}">Say it</mark><mark> once. Then</mark> stop.</p>' and placed == {"h-0"}


def test_marking_changes_no_markup_and_keeps_whitespace_only_where_the_browser_does():
    """Unmarked again, the page's text is the article's, tag for tag: a <pre>'s first newline, which the browser drops
    only right after <pre>, stays outside a mark; text straight in a list is marked, its whitespace isn't."""
    out, placed = marked("<p>Before:</p><pre>\ncode()\n</pre>", "Before: code()")
    assert out == '<p><mark id="h-0">Before:</mark></p><pre>\n<mark>code()</mark>\n</pre>' and placed == {"h-0"}
    out, placed = marked("<ul>stray text<li>item</li>\n</ul>", "stray text item")
    assert out == '<ul><mark id="h-0">stray text</mark><li><mark>item</mark></li>\n</ul>' and placed == {"h-0"}
    assert marked("<p>a\ufeffb c\x1fd</p>", "a b", "c d")[1] == {"h-0"}  # whitespace as the Reader's JavaScript reads it
    # Unmarking can't tell <pre><mark>\nz from <pre>\n<mark>z: the first assertion above pins that one.
    fixtures = ["<p>One <em>two</em></p>",
                "<h2>T</h2><p>The <em>first</em> rule &amp; <a href=\"https://x.example/?a=1&amp;b=2\">more</a></p>\n<blockquote><p>Quoted.</p></blockquote>"
                "<table><tbody><tr><td>cell one</td>\n<td>cell two</td></tr></tbody></table><ol><li>x<br>y</li></ol><pre>\n\nz</pre>"]
    for markup in fixtures:
        words = re.sub(r"<[^>]*>", " ", markup).split()
        out, _ = marked(markup, *(" ".join(words[i:i + 3]) for i in range(0, len(words), 2)))
        assert "<mark" in out and stdhtml.unescape(re.sub(r"<mark[^>]*>|</mark>", "", out)) == stdhtml.unescape(markup)


def test_a_byline_names_a_site_the_author_already_names_once():
    assert share.byline("Ada Quill from The Weekly Margin", "The Weekly Margin") == "Ada Quill from The Weekly Margin"
    assert share.byline("Max Read", "X") == "Max Read · X" and share.byline(None, " site ") == "site" and share.byline(" ", None) == ""


def test_nothing_outside_the_allowlist_reaches_the_page(owner, lib, anon, conn, app):
    """Every field of the document and its highlights that the page may not show is set to a marker, and one field
    nobody has thought of yet is added: a page that shows any of them fails here, whatever the field."""
    shown = {"title", "author", "site_name", "word_count"}  # what ALLOWED reads from the document's data; `url` is the original's column
    rows = conn.execute("SELECT id, remote_key, data_json FROM item WHERE remote_key IN (?, ?)", (f"doc:{SLOW}", f"hl:{HL}")).fetchall()
    with conn:
        for row in rows:
            data = json.loads(row["data_json"])
            keep = shown if row["remote_key"].startswith("doc:") else {"content"}
            data = {k: v if k in keep | {"id", "parent_id"} else f"LEAK-{k}" for k, v in data.items()} | {"added_later": "LEAK-added"}
            conn.execute("UPDATE item SET data_json = ? WHERE id = ?", (json.dumps(data), row["id"]))
    made = make(owner)
    link = conn.execute("SELECT * FROM share_link").fetchone()
    token = path_of(made)[3:]
    assert set(share.page(conn, link, token, lambda key: True)) == set(share.ALLOWED)
    page = anon.get(made["path"]).text
    assert PASSAGE in page and "Ana Example" in page
    assert "LEAK" not in page
    assert SLOW not in page.replace(f"https://example.org/{SLOW}", "") and HL not in page  # no ids, but the original's address
    assert "reader.example" not in page and "/ui/" not in page and "#/" not in page  # no Reader address, no way into loam


def test_a_script_in_the_article_is_removed_and_could_not_run(owner, lib, anon, conn):
    """The fixture has a <script>, an onclick and a style attribute; a link's copy of the text that somehow kept them
    (made before a sanitiser change, or by a bug) is sanitised again as it's served, and the CSP allows no script
    whatever is sent."""
    made = make(owner)
    with conn:
        conn.execute("UPDATE share_link SET html = html || ?",
                     ('<script>alert("stored")</script><img src="x" onerror="alert(2)"><a href="javascript:alert(3)">j</a><p onclick="steal()">x</p>',))
    res = anon.get(made["path"])
    page = res.text
    assert "<script" not in page and "alert" not in page and "onclick" not in page and "onerror" not in page and "javascript:" not in page
    assert "steal()" not in page and "style=" not in page
    csp = res.headers["content-security-policy"]
    assert csp.startswith("default-src 'none';") and "script-src" not in csp  # default-src 'none' covers scripts: none run


# --- expired, revoked, unknown: one 404 --------------------------------------------------------------------------------


def test_expired_revoked_and_unknown_links_answer_the_same_404(owner, lib, anon, clock):
    made, other = make(owner), make(owner)
    unknown = anon.get("/s/" + "A" * 43)
    assert unknown.status_code == 404
    clock.at(share.LIFETIME - timedelta(seconds=1))
    assert anon.get(made["path"]).status_code == 200
    clock.at(share.LIFETIME + timedelta(seconds=1))
    expired = anon.get(made["path"])
    clock.at(timedelta(0))
    assert owner.delete(f"/ui/api/shares/{other['id']}").status_code == 204
    revoked = anon.get(other["path"])
    for res in (expired, revoked, anon.get("/s/not-a-token"), anon.post(made["path"]), anon.get(made["path"] + "/more"), anon.get("/s/")):
        assert (res.status_code, res.content) == (404, unknown.content)
        assert {k: v for k, v in res.headers.items() if k != "content-length"} == \
            {k: v for k, v in unknown.headers.items() if k != "content-length"}
    assert "doesn’t work" in unknown.text and "<script" not in unknown.text


def test_the_daily_purge_deletes_expired_links_and_their_ids_are_never_reused(owner, lib, conn, clock, app):
    first = make(owner)
    clock.at(timedelta(days=7))
    kept = make(owner)
    clock.at(share.LIFETIME + timedelta(seconds=1))
    app.state.scheduler._purge()
    assert [r["id"] for r in conn.execute("SELECT id FROM share_link")] == [kept["id"]]
    assert make(owner)["id"] > kept["id"] > first["id"]


# --- the rate limit -----------------------------------------------------------------------------------------------------


def test_the_31st_request_in_a_minute_from_one_address_is_429_and_guesses_count(owner, lib, anon):
    made = make(owner)
    for i in range(share.PER_ADDRESS - 1):
        # A forwarded address from a peer that isn't the trusted proxy counts for nothing: one client, whatever it claims.
        assert anon.get(f"/s/{'B' * 42}{i % 10}", headers={"X-Forwarded-For": f"203.0.113.{i}", "CF-Connecting-IP": f"198.51.100.{i}"}).status_code == 404
    assert anon.get(made["path"]).status_code == 200  # the 30th
    busy = anon.get(made["path"])
    assert busy.status_code == 429 and busy.headers["retry-after"] == "60"
    assert busy.headers["cache-control"] == "private, no-store" and "set-cookie" not in busy.headers
    # An image of a live link answers 429 too, before the token is looked at: no way to tell a live one from a guess.
    assert anon.get(f"{made['path']}/i/{'0' * 32}").status_code == 429
    assert anon.get(f"/s/{'C' * 43}/i/{'0' * 32}").status_code == 429


def test_one_link_is_limited_wherever_it_is_opened_from(owner, lib, anon, app):
    app.state.share_limits.link = share.Limiter(2)
    made, other = make(owner), make(owner)
    assert [anon.get(made["path"]).status_code for _ in range(3)] == [200, 200, 429]
    assert anon.get(other["path"]).status_code == 200


def test_the_limiter_counts_a_minute_per_key_only_what_it_lets_in_and_forgets_ended_ones():
    now = [0.0]
    limit = share.Limiter(3, clock=lambda: now[0])
    assert [limit.hit("a") for _ in range(4)] == [True, True, True, False]
    assert limit.hit("b") and limit.full("a") and not limit.full("b")
    now[0] = 30.0
    assert not limit.hit("a")  # a refusal isn't counted
    now[0] = 60.0  # a's minute is over
    assert not limit.full("a") and [limit.hit("a") for _ in range(4)] == [True, True, True, False]
    now[0] = 200.0
    limit.hit("c")
    assert set(limit._windows) == {"c"}  # a and b, their minutes over, are gone


def test_past_max_keys_a_new_key_is_refused_and_counted_ones_go_on(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(share.Limiter, "MAX_KEYS", 3)
    limit = share.Limiter(2, clock=lambda: now[0])
    assert [limit.hit(k) for k in ("a", "b", "c", "d")] == [True, True, True, False]  # fails closed for the new one
    assert limit.hit("a") and not limit.full("d")
    now[0] = 61.0  # the minute over, the old keys go and room is made
    assert limit.hit("d")


def test_behind_the_trusted_proxy_each_client_counts_apart(owner, lib, anon, app, monkeypatch):
    """Cloudflare's CF-Connecting-IP, from Traefik (the trusted proxy, Cloudflare in front), is the client login lockout
    counts: one client at its limit doesn't hold up another behind the same proxy."""
    app.state.settings = dataclasses.replace(app.state.settings, trusted_proxy="traefik.edge", cloudflare=True)
    monkeypatch.setattr(auth, "_proxy_addresses", lambda host: {"testclient"} if host == "traefik.edge" else set())
    one, two = {"CF-Connecting-IP": "203.0.113.7"}, {"CF-Connecting-IP": "198.51.100.9"}
    assert [anon.get(f"/s/{'G' * 43}", headers=one).status_code for _ in range(share.PER_ADDRESS + 1)][-2:] == [404, 429]
    assert anon.get(f"/s/{'G' * 43}", headers=two).status_code == 404
    assert anon.get(f"/s/{'G' * 43}", headers={"CF-Connecting-IP": "2001:db8:1:2::5"}).status_code == 404


def test_an_ipv6_client_counts_by_its_64():
    class Req:
        def __init__(self, host):
            self.client = type("C", (), {"host": host})()
            self.app = type("A", (), {"state": type("S", (), {"settings": type("T", (), {"trusted_proxy": None})()})()})()
            self.headers = {}

    assert share.client(Req("2001:db8:1:2:aaaa::1")) == share.client(Req("2001:db8:1:2:bbbb::9")) == "2001:db8:1:2::/64"
    assert share.client(Req("2001:db8:1:3::1")) != share.client(Req("2001:db8:1:2::1"))
    assert share.client(Req("192.0.2.7")) == "192.0.2.7"


# --- headers --------------------------------------------------------------------------------------------------------------


def test_the_page_says_noindex_no_referrer_nosniff_no_store_and_sets_no_cookie(owner, lib, anon):
    made = make(owner)
    for res in (anon.get(made["path"]), anon.get("/s/" + "D" * 43)):
        h = res.headers
        assert h["x-robots-tag"] == "noindex, nofollow, noarchive"
        assert h["content-security-policy"] == ("default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; "
                                                "form-action 'none'; frame-ancestors 'none'")
        assert h["referrer-policy"] == "no-referrer" and h["x-content-type-options"] == "nosniff"
        assert h["cache-control"] == "private, no-store" and h["x-frame-options"] == "DENY"
        assert "set-cookie" not in h
        assert '<meta name="robots" content="noindex, nofollow, noarchive">' in res.text
    assert '<meta name="referrer" content="no-referrer">' in anon.get(made["path"]).text
    css = anon.get("/s/share.css")
    assert css.status_code == 200 and css.headers["content-type"] == "text/css; charset=utf-8" and "set-cookie" not in css.headers
    # Everything else keeps loam's own policy.
    assert anon.get("/ui/api/me").headers["content-security-policy"].startswith("default-src 'self'; script-src 'self'")


def test_the_articles_images_are_loams_copies_and_a_visitor_never_makes_loam_fetch(owner, lib, anon, app, fake_web, conn):
    photo = "https://img.example/photo.png?w=600&q=80"  # the fixture's photo; its tracking pixel went when it was sanitised
    key, images = html.image_key(photo), app.state.reading_images
    text = library.text({"id": SLOW, "html_content": ARTICLE + '<p><img src="https://img.example/gone.png" alt="Gone"></p>'})
    with db.write(conn):
        store.store_item(conn, store.list_sources(conn, lib)[0], library.Library, text, text.remote_key)
    made = make(owner)  # sharing fetches the article's images in the background, as reading it would
    token = path_of(made)[3:]
    for _ in range(100):
        if images.path(key).is_file() and len(fake_web.seen) >= 2:
            break
        time.sleep(0.05)
    seen = len(fake_web.seen)
    page = anon.get(made["path"]).text
    assert f'<img src="/s/{token}/i/{key}" alt="A shelf of books" width="600" height="400">' in page
    assert 'alt="Gone"' not in page  # loam has no copy (the image server said 404): left out, not shown broken
    assert "img.example" not in page and "track.example" not in page
    img = anon.get(f"/s/{token}/i/{key}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    assert img.headers["cache-control"] == "private, no-store" and img.headers["x-content-type-options"] == "nosniff"
    assert anon.get(f"/s/{token}/i/{html.image_key('https://img.example/gone.png')}").status_code == 404
    assert anon.get(f"/s/{token}/i/{'0' * 32}").status_code == 404  # only an image of this article: never an open proxy
    assert anon.get(f"/s/{'E' * 43}/i/{key}").status_code == 404
    assert len(fake_web.seen) == seen  # nothing a visitor asked for made loam fetch


# --- yours: make, list, revoke; a link goes with its document ---------------------------------------------------------


def test_settings_lists_live_links_and_revokes_one_or_all(owner, lib, anon, clock):
    a = make(owner)
    clock.at(timedelta(minutes=1))
    b = make(owner)
    anon.get(a["path"])
    listed = owner.get("/ui/api/shares").json()["shares"]
    assert [(s["id"], s["title"], s["document_id"], s["views"]) for s in listed] == \
        [(b["id"], "Slow reading is a skill", SLOW, 0), (a["id"], "Slow reading is a skill", SLOW, 1)]
    assert listed[1]["expires_at"] > listed[1]["created_at"] and listed[1]["last_viewed_at"]
    assert set(listed[0]) == {"id", "kind", "document_id", "title", "created_at", "expires_at", "views", "last_viewed_at"}  # never a token
    assert listed[0]["kind"] == "article"
    assert owner.delete(f"/ui/api/shares/{a['id']}").status_code == 204
    assert anon.get(a["path"]).status_code == 404 and anon.get(b["path"]).status_code == 200
    assert owner.delete(f"/ui/api/shares/{a['id']}").status_code == 404
    assert owner.delete("/ui/api/shares").status_code == 204
    assert anon.get(b["path"]).status_code == 404 and owner.get("/ui/api/shares").json() == {"shares": []}
    clock.at(share.LIFETIME + timedelta(minutes=2))
    make(owner)
    clock.at(share.LIFETIME * 2 + timedelta(minutes=3))
    assert owner.get("/ui/api/shares").json() == {"shares": []}  # expired: not listed, before the purge too


def test_a_link_keeps_working_when_the_article_is_archived_and_its_highlights_stay_live(owner, lib, anon, conn):
    made = make(owner)
    assert owner.patch(f"{R}/documents/{SLOW}", json={"location": "archive"}).status_code == 200
    with db.write(conn):  # the link's own copy is what it shows, whatever the document's text is now
        conn.execute("DELETE FROM item WHERE remote_key = ?", (f"text:{SLOW}",))
    page = anon.get(made["path"])
    assert page.status_code == 200 and "You cannot read everything" in page.text and listed(page.text) == [PASSAGE]


def test_sharing_an_archived_article_shares_its_text(owner, lib, anon, conn):
    assert owner.patch(f"{R}/documents/{SLOW}", json={"location": "archive"}).status_code == 200
    assert "You cannot read everything" in anon.get(make(owner)["path"]).text


def test_the_article_deleted_or_its_integration_deleted_ends_its_links(owner, lib, anon, conn):
    deleted = make(owner)
    assert owner.delete(f"{R}/documents/{SLOW}").status_code == 204
    assert anon.get(deleted["path"]).status_code == 404
    last = make(owner, doc=NEWS)
    store.delete_integration(conn, lib)  # Settings can't (it holds the only copy), but the cascade would take them
    assert anon.get(last["path"]).status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM share_link").fetchone()[0] == 0  # the copies of the text with them


def test_only_the_shared_documents_highlights_show(owner, lib, anon, conn):
    theirs = owner.post(f"{R}/documents/{NEWS}/highlights", json={"content": "Hello from the newsletter."})
    assert theirs.status_code == 201, theirs.text
    page = anon.get(make(owner)["path"]).text
    assert PASSAGE in page and "Hello from the newsletter" not in page
    other = anon.get(make(owner, doc=NEWS)["path"]).text
    assert listed(other) == ["Hello from the newsletter."] and PASSAGE not in other


def test_relative_links_in_the_article_never_point_into_loam(owner, lib, anon, conn):
    links = ('<p><a href="/p/other">a</a> <a href="//evil.example/x">b</a> <a href="#note">c</a> <a href="https://ok.example/">d</a>'
             ' <a href="https:foo">e</a> <a href="http:/bar">f</a> <a href="mailto:me@example.org">g</a></p>')  # no host: as relative ones
    with conn:
        for doc in (SLOW, NEWS):
            row = conn.execute("SELECT id, data_json FROM item WHERE remote_key = ?", (f"text:{doc}",)).fetchone()
            data = json.loads(row["data_json"])
            data["html"] += links
            conn.execute("UPDATE item SET data_json = ? WHERE id = ?", (json.dumps(data), row["id"]))
    page = anon.get(make(owner)["path"]).text  # the original is https://example.org/<id>: they point there
    for href in ("https://example.org/p/other", "https://evil.example/x", f"https://example.org/{SLOW}#note", "https://ok.example/",
                 "https://example.org/foo", "mailto:me@example.org"):
        assert f'<a href="{href}" rel="noopener noreferrer">' in page
    assert '<a rel="noopener noreferrer">f</a>' in page  # http:/bar can't be resolved against an https page: it goes
    hrefs = re.findall(r'href="([^"]*)"', page)
    assert all(h.startswith(("https://", "http://", "mailto:", "#highlights", "#h-", "/s/share.css")) for h in hrefs), hrefs
    news = anon.get(make(owner, doc=NEWS)["path"]).text  # forwarded mail: no http(s) original, so they go
    assert '<a rel="noopener noreferrer">a</a>' in news and "evil.example" not in news and 'href="/p/' not in news
    assert '<a rel="noopener noreferrer">e</a>' in news and "https:foo" not in news
    assert '<a href="https://ok.example/" rel="noopener noreferrer">d</a>' in news


def test_loams_headers_are_forced_everywhere_but_on_the_share_page(app, anon):
    """Only the share page may set its own CSP: a route anywhere else that sets one gets loam's all the same. Every
    route under /s is the share page's."""
    shared = [r for r in iter_route_contexts(app.routes) if (r.path or "").startswith("/s")]  # included routers stay nested
    assert len(shared) == 5 and {r.original_route.endpoint.__module__ for r in shared} == {"loam.share"}

    @app.get("/own-headers")
    def own_headers() -> Response:
        return Response("x", headers={"Content-Security-Policy": "default-src *", "Referrer-Policy": "unsafe-url", "X-Frame-Options": "ALLOWALL"})

    h = anon.get("/own-headers").headers
    assert h["content-security-policy"] == auth.SECURITY_HEADERS["Content-Security-Policy"]
    assert h["referrer-policy"] == "no-referrer" and h["x-frame-options"] == "DENY"
    image = anon.get(f"/ui/api/reading/images/{SLOW}/{'0' * 32}").headers  # a real route that sets headers of its own
    assert image["content-security-policy"] == auth.SECURITY_HEADERS["Content-Security-Policy"]


def test_only_your_session_makes_links(owner, lib, anon, mint, app):
    assistant = bearer(app, mint("assistant", "read", "reading")["token"])
    assert assistant.post(f"/api/v1/reading/documents/{SLOW}/shares", json={}).status_code == 404
    assert assistant.get("/api/v1/shares").status_code == 404
    assert anon.post(f"{R}/documents/{SLOW}/shares", json={}).status_code == 401
    assert anon.get("/ui/api/shares").status_code == 401


def test_a_share_shows_the_highlights_as_they_are_now(owner, lib, anon):
    """One made a moment before shows, one deleted doesn't, a note never."""
    made = owner.post(f"{R}/documents/{SLOW}/highlights", json={"content": "Most of what arrives deserves a glance", "notes": "mine"})
    assert made.status_code == 201
    assert owner.delete(f"{R}/highlights/{HL}").status_code == 204
    page = anon.get(make(owner)["path"]).text
    assert listed(page) == ["Most of what arrives deserves a glance"] and "mine" not in page and PASSAGE not in listed(page)


# --- a vault's note (ADR 0015 § Notes) -------------------------------------------------------------------------------

V = "/ui/api/vaults"
SHARED = "Notes/Shared.md"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64  # an image by its first bytes, as the vault's attachments are checked
# The note, its frontmatter all markers: none of it may reach the page. Its text is what the page shows.
VAULT_NOTES = {
    SHARED: "---\ntitle: A shared note\ntype: LEAK-type\ntags: [LEAK-tag]\nsummary: LEAK-summary\nsources: [LEAK-source]\ncreated: 2026-01-02\n---\n"
            "# A shared note\nThe point of it, in **bold**. See [[Other]] and [[Other|that one]].\n\n![[photo.png]]\n\n![[Other]]\n",
    "Notes/Other.md": "LEAK-other-body\n",
    "Private/Secret.md": "LEAK-hidden-body\n",
    "Attachments/chart.png": "not an image at all\n",
}


@pytest.fixture
def remote(monkeypatch):
    """The vault's GitHub: the note, another one, a note hidden from agents, and its attachments: a photo, an image
    hidden from agents and a file that isn't an image."""
    remote = VaultRemote(monkeypatch, notes=VAULT_NOTES)
    for path in ("Attachments/photo.png", "Attachments/Private/hidden.png"):
        (remote.mac / path).parent.mkdir(parents=True, exist_ok=True)
        (remote.mac / path).write_bytes(PNG)
    remote.commit("images")
    return remote


@pytest.fixture
def vault(owner, remote):
    """The vault, named only by markers."""
    return connect(owner, remote, name="LEAK-vault", tags=("leaktag",), hidden_paths=["Private/", "Attachments/Private/"],
                   obsidian_vault="LEAK-obsidian")


def rendered(vid: int, extra: str = "") -> str:
    """The note as the app sends it to share (web/src/lib/knowledge.ts shareHtml: wikilinks as text, the embedded note
    left out, the image the vault's), and `extra` as a page that went wrong might have it."""
    return (f'<h1 data-src="0,16">A shared note</h1>\n<p data-src="17,90">The point of it, in <strong>bold</strong>. See Other and that one.</p>\n'
            f'<p><img src="/ui/api/vaults/{vid}/files/Attachments/photo.png" alt="A photo"></p>\n{extra}')


def share_note(owner, vid: int, html: str, path: str = SHARED, etag: str | None = None):
    etag = etag or owner.get(f"{V}/{vid}/notes/{path}").json()["etag"]
    return owner.post(f"{V}/{vid}/shares", json={"path": path, "etag": etag, "html": html})


def made_note(owner, vid: int, html: str | None = None) -> dict:
    res = share_note(owner, vid, rendered(vid) if html is None else html)
    assert res.status_code == 201, res.text
    return res.json()


def test_a_note_is_shared_on_the_same_quiet_page_from_its_copy(owner, vault, anon):
    made = made_note(owner, vault)
    assert made["path"].startswith("/s/") and len(made["path"]) == len("/s/") + 43
    assert {k: made[k] for k in ("kind", "vault_id", "note_path", "title")} == \
        {"kind": "note", "vault_id": vault, "note_path": SHARED, "title": "A shared note"}
    res = anon.get(made["path"])
    assert res.status_code == 200, res.text
    page = res.text
    assert "<title>A shared note</title>" in page and page.count("<h1>") == 1  # the heading that repeats the title, once
    assert "The point of it, in <strong>bold</strong>. See Other and that one." in page
    assert '<input type="checkbox" id="theme" class="theme"' in page and "<script" not in page  # the article's page, its switch
    assert res.headers["content-security-policy"].startswith("default-src 'none';") and res.headers["x-robots-tag"] == "noindex, nofollow, noarchive"
    assert res.headers["referrer-policy"] == "no-referrer" and res.headers["cache-control"] == "private, no-store" and "set-cookie" not in res.headers
    assert '<p class="meta">' not in page and 'id="highlights"' not in page  # no byline, original or passages: a note has none


def test_nothing_of_a_note_outside_its_copy_reaches_the_page(owner, vault, anon, conn):
    """The note's frontmatter, its path, its vault (by its name, tag, Obsidian name and id) and the other notes are
    markers; the copy is sent with what a renderer gone wrong might add: tooltips, data attributes, links into loam,
    into Obsidian and to another note, a contact, another vault's image, the web's and an image hidden from agents.
    None of it may reach the page, and the page's fields are the allowlist."""
    hostile = ('<p title="Open in Obsidian’s LEAK-obsidian vault" data-src="LEAK-src" lang="LEAK-lang">'
               f'<a href="#/knowledge/{vault}/n/Notes%2FOther.md" title="LEAK-title">Other</a> '
               '<a href="obsidian://open?vault=LEAK-obsidian&amp;file=Notes%2FOther">far</a> '
               '<a href="#/contacts/01LEAKCONTACT0000000000000">contact</a> <a href="/ui/api/vaults">api</a> '
               '<a href="https://example.org/ok">a site</a></p>'
               f'<img src="/ui/api/vaults/{vault + 1}/files/Attachments/photo.png" alt="LEAK-other-vault">'
               '<img src="https://img.example/photo.png" alt="LEAK-web">'
               f'<img src="/ui/api/vaults/{vault}/files/Attachments/Private/hidden.png" alt="LEAK-hidden">'
               f'<img src="/ui/api/vaults/{vault}/files/Attachments/chart.png" alt="LEAK-not-an-image">'
               f'<img src="/ui/api/vaults/{vault}/files/Attachments/x/../Private/hidden.png" alt="LEAK-dots">'
               f'<img src="https://vault.invalid/{"0" * 40}" alt="LEAK-forged">'
               '<script>LEAK()</script><span class="LEAK-class" role="LEAK-role">.</span>')
    made = made_note(owner, vault, rendered(vault, hostile))
    page = anon.get(made["path"]).text
    assert "Other" in page and '<a href="https://example.org/ok" rel="noopener noreferrer">a site</a>' in page
    assert "LEAK" not in page, re.findall(r".{40}LEAK.{40}", page)
    assert "Notes/" not in page and "Shared.md" not in page and "leaktag" not in page and "2026-01-02" not in page
    assert f"/vaults/{vault}" not in page and "/ui/" not in page and "#/" not in page and "obsidian:" not in page
    hrefs = re.findall(r'href="([^"]*)"', page)
    assert all(h.startswith(("https://example.org/", "/s/share.css")) for h in hrefs), hrefs
    assert len(re.findall(r"<img ", page)) == 1  # the photo, the link's own copy
    link = conn.execute("SELECT * FROM share_link").fetchone()
    stored = link["html"]  # kept as it's shown: no address into loam, and only the image copied
    assert "/ui/" not in stored and "#/" not in stored and "LEAK" not in stored and stored.count("<img ") == 1
    assert list(json.loads(link["image_paths_json"]).values()) == ["Attachments/photo.png"]
    fields = share.page(conn, link, made["path"][3:], lambda key: True)
    assert set(fields) == set(share.ALLOWED)
    assert {k: v for k, v in fields.items() if k not in ("title", "html")} == \
        {"author": None, "site_name": None, "reading_minutes": None, "original_url": None, "passages": [], "anchored": {}}


def test_a_note_copy_that_somehow_kept_an_address_into_loam_loses_it_as_its_served(owner, vault, anon, conn):
    """The copy is stored without relative links; one that has them all the same (made before a change, or by a bug)
    is cleaned again as it's served: the link keeps its text, never its href."""
    made = made_note(owner, vault)
    with db.write(conn):
        conn.execute("UPDATE share_link SET html = html || ?", (f'<p><a href="#/knowledge/{vault}/n/Notes%2FOther.md">Other</a>'
                                                                 ' <a href="/ui/api/vaults" title="LEAK">api</a></p>',))
    page = anon.get(made["path"]).text
    assert '<a rel="noopener noreferrer">Other</a>' in page and '<a rel="noopener noreferrer">api</a>' in page
    assert "#/knowledge" not in page and "/ui/" not in page and "LEAK" not in page


def test_a_notes_image_comes_only_from_the_links_own_copy(owner, remote, vault, anon, app, conn):
    made = made_note(owner, vault)
    token = made["path"][3:]
    key = html.image_key(share.VAULT_IMAGE + git(remote.mac, "rev-parse", "HEAD:Attachments/photo.png").strip())
    page = anon.get(made["path"]).text
    assert f'<img src="/s/{token}/i/{key}" alt="A photo">' in page
    img = anon.get(f"/s/{token}/i/{key}")
    assert (img.status_code, img.content, img.headers["content-type"]) == (200, PNG, "image/png")
    assert img.headers["cache-control"] == "private, no-store" and img.headers["x-content-type-options"] == "nosniff"
    assert anon.get(f"/s/{token}/i/{'0' * 32}").status_code == 404
    other = made_note(owner, vault, "<p>No image.</p>")
    assert anon.get(f"{other['path']}/i/{key}").status_code == 404  # another link's image: never this one's
    with db.write(conn):  # its attachment hidden from agents since: the image answers 404 while it is, as the note would
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.hidden_paths', json('[\"Attachments/\"]')) WHERE id = ?", (vault,))
    assert anon.get(f"/s/{token}/i/{key}").status_code == 404
    page = anon.get(made["path"]).text
    assert "The point of it" in page and "<img" not in page
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.hidden_paths', json('[]')) WHERE id = ?", (vault,))
    assert anon.get(f"/s/{token}/i/{key}").status_code == 200
    app.state.reading_images.path(key).unlink()  # the copy gone: the page leaves the image out, not shown broken
    assert "<img" not in anon.get(made["path"]).text and anon.get(f"/s/{token}/i/{key}").status_code == 404


def test_an_image_path_that_climbs_out_of_attachments_is_never_copied(owner, vault, app, conn):
    """`Attachments/x/../Private/hidden.png` names an image hidden from agents by a path that isn't under its hidden
    folder: refused as a path (vault.clean_path), and git's answer is taken only for the path asked for."""
    request = type("Request", (), {"app": app})()  # all notes.embedded reads of it: the app's integrations, for the clone
    acc, files = notes.access_for(conn, agents.OWNER_ID, vault), f"/ui/api/vaults/{vault}/files/"
    assert notes.embedded(request, acc, files + "Attachments/photo.png")[0] == "Attachments/photo.png"
    assert notes.embedded(request, acc, files + "Attachments/Private/hidden.png") is None  # hidden from agents
    for climbing in ("Attachments/x/../Private/hidden.png", "Attachments//Private/hidden.png", "Attachments/./Private/hidden.png",
                     "Attachments/x/%2E%2E/Private/hidden.png"):
        assert notes.embedded(request, acc, files + climbing) is None, climbing


def test_a_note_link_is_a_copy_an_edit_does_not_change(owner, remote, vault, anon, app):
    made = made_note(owner, vault)
    remote.write(SHARED, VAULT_NOTES[SHARED].replace("title: A shared note", "title: Renamed in its frontmatter").replace("The point", "A new point"))
    sync(app, vault)
    page = anon.get(made["path"]).text
    assert "The point of it" in page and "A new point" not in page and "<title>A shared note</title>" in page
    stale = share_note(owner, vault, rendered(vault), etag="0" * 40)
    assert stale.status_code == 412 and stale.json()["error"]["code"] == "stale"


def test_a_note_link_hides_with_its_vault_and_goes_with_the_note(owner, vault, anon, conn, app):
    made, kept = made_note(owner, vault), made_note(owner, vault)
    token = made["path"][3:]
    key = re.search(rf"/s/{token}/i/([0-9a-f]{{32}})", anon.get(made["path"]).text)[1]
    assert owner.patch(f"{INT}/{vault}", json={"enabled": False}).status_code == 200  # switched off: 404 while it lasts
    gone = anon.get("/s/" + "Z" * 43)
    for res in (anon.get(made["path"]), anon.get(f"/s/{token}/i/{key}")):
        assert (res.status_code, res.content) == (404, gone.content)
    assert share_note(owner, vault, rendered(vault)).status_code == 422  # and no new link: it would be the 404
    assert owner.patch(f"{INT}/{vault}", json={"enabled": True}).status_code == 200
    assert anon.get(made["path"]).status_code == 200
    with db.write(conn):  # the note under a path hidden from agents now: 404 while it is
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.hidden_paths', json('[\"Notes/\"]')) WHERE id = ?", (vault,))
    assert anon.get(made["path"]).status_code == 404
    with db.write(conn):
        conn.execute("UPDATE integration SET config_json = json_set(config_json, '$.hidden_paths', json('[]')) WHERE id = ?", (vault,))
    assert anon.get(made["path"]).status_code == 200
    renamed = owner.patch(f"{V}/{vault}/notes/{SHARED}", json={"rename": "Notes/Moved.md"})
    assert renamed.status_code == 200, renamed.text  # renamed or moved, the note's item goes, and its links with it
    assert anon.get(made["path"]).status_code == 404 and anon.get(kept["path"]).status_code == 404
    assert conn.execute("SELECT COUNT(*) FROM share_link").fetchone()[0] == 0
    moved = owner.get(f"{V}/{vault}/notes/Notes/Moved.md").json()
    again = share_note(owner, vault, rendered(vault), path="Notes/Moved.md", etag=moved["etag"])
    assert again.status_code == 201, again.text
    assert owner.delete(f"{V}/{vault}/notes/Notes/Moved.md").status_code == 204  # deleted: its links too
    assert anon.get(again.json()["path"]).status_code == 404 and conn.execute("SELECT COUNT(*) FROM share_link").fetchone()[0] == 0


def test_a_note_of_a_vault_loam_only_reads_is_shared_and_one_hidden_from_agents_never(owner, vault, anon, app):
    assert owner.patch(f"{INT}/{vault}", json={"permission": "read"}).status_code == 200
    assert anon.get(made_note(owner, vault)["path"]).status_code == 200
    hidden = owner.get(f"{V}/{vault}/notes/Private/Secret.md").json()
    assert hidden["hidden"] is True
    assert share_note(owner, vault, "<p>x</p>", path="Private/Secret.md", etag=hidden["etag"]).status_code == 404
    assert share_note(owner, vault, "<p>x</p>", path="Notes/Nowhere.md", etag="0" * 40).status_code == 404
    # Yours alone: the route doesn't exist for an agent, and a stranger is asked to log in.
    made = owner.post("/ui/api/agents", json={"name": "curator", "scopes": ["read", "write", "reading"], "vault_grants": [{"vault_id": vault, "level": "read"}]})
    assert made.status_code == 201, made.text
    agent = bearer(app, owner.post(f"/ui/api/agents/{made.json()['id']}/tokens").json()["token"])
    assert agent.get(f"/api/v1/vaults/{vault}/notes/{SHARED}").status_code == 200  # it may read the note
    assert agent.post(f"/api/v1/vaults/{vault}/shares", json={"path": SHARED, "etag": "0" * 40, "html": ""}).status_code == 404
    assert anon.post(f"{V}/{vault}/shares", json={"path": SHARED, "etag": "0" * 40, "html": ""}).status_code == 401


def test_a_private_note_is_never_shared_and_you_are_told_why(owner, remote, vault, app):
    """A #private note isn't one agents may all see, so it isn't shared either; the answer, yours, says why."""
    remote.write("Notes/Clinic.md", "---\ntitle: Clinic\n---\nThe third floor. #private\n")
    sync(app, vault)
    res = share_note(owner, vault, "<p>x</p>", path="Notes/Clinic.md")
    assert res.status_code == 404 and "This note is #private" in res.json()["error"]["message"], res.text


def test_settings_lists_note_links_beside_article_links_and_revokes_them(owner, lib, vault, anon):
    article, note = make(owner), made_note(owner, vault)
    anon.get(note["path"])
    listed = owner.get("/ui/api/shares").json()["shares"]
    assert [(s["kind"], s["title"], s["views"]) for s in listed] == [("note", "A shared note", 1), ("article", "Slow reading is a skill", 0)]
    assert set(listed[0]) == {"id", "kind", "vault_id", "note_path", "title", "created_at", "expires_at", "views", "last_viewed_at"}
    assert (listed[0]["vault_id"], listed[0]["note_path"]) == (vault, SHARED)  # yours to open from Settings, never on the page
    assert owner.delete(f"/ui/api/shares/{note['id']}").status_code == 204
    assert anon.get(note["path"]).status_code == 404 and anon.get(article["path"]).status_code == 200
    again = made_note(owner, vault)
    assert again["id"] > note["id"] > article["id"]  # never reused
    assert owner.delete("/ui/api/shares").status_code == 204
    assert anon.get(again["path"]).status_code == 404 and anon.get(article["path"]).status_code == 404


def test_a_note_is_sanitised_without_tooltips_and_only_with_the_images_kept():
    clean = html.sanitize_note('<p title="Work vault" lang="en" class="x" id="y">a<img src="/x.png" alt="b"><img src="https://w.example/i.png"></p>',
                               lambda src: src == "/x.png")
    assert clean == '<p>a<img src="/x.png" alt="b"></p>'
    assert html.with_srcs(clean, lambda src: "https://vault.invalid/1") == '<p>a<img src="https://vault.invalid/1" alt="b"></p>'
    assert html.with_srcs(clean, lambda src: None) == "<p>a</p>"


def test_an_article_never_keeps_an_image_of_the_invalid_domain():
    """A shared note's image copies are named by `https://vault.invalid/<sha>`: an article naming one keeps no image."""
    for src in ("https://vault.invalid/abc", "http://x.INVALID/y", "https://invalid/z", "http://[::1"):
        assert "<img" not in html.sanitize(f'<p>a<img src="{src}" alt="x"></p>'), src
    assert "<img" in html.sanitize('<p>a<img src="https://invalid.example/ok.png" alt="x"></p>')


def test_a_note_too_complex_or_with_a_frontmatter_that_doesnt_read_is_never_shared(owner, remote, vault, app, anon, conn):
    nested = "<div>" * (html.TAGS_MAX + 1) + "x"  # nested past the sanitiser's limit (ADR 0027): refused before it's read
    res = share_note(owner, vault, nested)
    assert res.status_code == 422 and res.json()["error"]["code"] == "too_complex"
    flat = share_note(owner, vault, "<p>x</p>" * 50_001)  # not deep, but past TAGS_MAX: too_complex alone stops it
    assert flat.status_code == 422 and flat.json()["error"]["code"] == "too_complex"
    deep = "<blockquote>" * (html.DEPTH_MAX + 1) + "x"  # under TAGS_MAX, but each view would sanitise it again: refused too
    res = share_note(owner, vault, deep)
    assert res.status_code == 422 and res.json()["error"]["code"] == "too_complex"
    assert not html.too_deep("<ul>" + "<li><p>a<br>b<img src=\"https://x.example/i.png\"></p></li>" * 5000 + "</ul>")
    assert share_note(owner, vault, "<blockquote>" * 100 + "x").status_code == 201
    # No closing `---`: the frontmatter is the note's text (vault.frontmatter), so its tags and sources would be shared.
    remote.write("Notes/Open.md", "---\ntitle: Open\ntags: [LEAK-tag]\nsources: [LEAK-source]\nThe text.\n")
    sync(app, vault)
    note = owner.get(f"{V}/{vault}/notes/Notes/Open.md").json()
    assert note["frontmatter_invalid"] is True
    res = share_note(owner, vault, "<p>tags: [LEAK-tag]</p>", path="Notes/Open.md", etag=note["etag"])
    assert res.status_code == 422 and res.json()["error"]["code"] == "frontmatter"
    assert conn.execute("SELECT COUNT(*) FROM share_link").fetchone()[0] == 1  # the 100 blockquotes' alone
