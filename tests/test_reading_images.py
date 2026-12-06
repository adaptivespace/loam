"""Reader images (ADR 0013): what an article keeps of its images, how loam fetches one (public addresses only,
pinned, at most 10 MB of a real image type, within a time limit), the cache on disk, and the route. A fake image server (httpx.MockTransport) and a fake resolver stand in for the internet."""

import asyncio
import ipaddress
import struct
import zlib

import httpx
import pytest

from detached import ARTICLE, SLOW, conn, lib  # noqa: F401  (fixtures)
from test_mcp import bearer
from loam import db, reading_images
from loam.integrations import html, library, store
from loam.reading_images import Images, image_type, public, system_resolve


def png(w: int = 4, h: int = 3) -> bytes:
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


PHOTO = png()
DNS = {"img.example": ["93.184.216.34"], "v6.example": ["2606:4700::1", "93.184.216.34"], "inside.example": ["93.184.216.34", "172.18.0.5"],
       "xn--strae-oqa.example": ["93.184.216.34"], "slow6.example": ["2606:4700::2", "93.184.216.34"],
       "automation": ["172.18.0.7"], "multicast.example": ["224.0.0.1"], "nat64.example": ["64:ff9b::7f00:1"], "mapped.example": ["::ffff:127.0.0.1"]}


class FakeWeb:
    """Image hosts by (address, Host): what loam connected to, and what it was asked."""

    def __init__(self):
        self.pages: dict = {"/photo.png": PHOTO}  # bytes, or a function making a fresh response
        self.seen: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.host == "2606:4700::1":
            raise httpx.ConnectError("no IPv6 route")
        if request.url.host == "2606:4700::2":
            raise httpx.ConnectTimeout("blackholed")
        page = self.pages.get(request.url.path)
        if page is None:
            return httpx.Response(404)
        return page() if callable(page) else httpx.Response(200, content=page, headers={"Content-Type": "image/jpeg"})


async def resolve(host: str, port: int) -> list[str]:
    try:
        return [str(ipaddress.ip_address(host))]  # a literal: as getaddrinfo would answer
    except ValueError:
        if host not in DNS:
            raise OSError("no such name") from None
        return DNS[host]


@pytest.fixture
def web():
    return FakeWeb()


@pytest.fixture
def images(tmp_path, web):
    return Images(tmp_path / "reading-images", 10 * 1024 * 1024, transport=web.transport, resolve=resolve)


def get(images: Images, url: str):
    return asyncio.run(images.get(html.image_key(url), url))


# --- what an article keeps ------------------------------------------------------------------------------------------------


def test_an_article_keeps_real_images_and_drops_trackers_and_anything_but_absolute_http():
    clean = html.sanitize('<p>x</p><img src="https://img.example/a.png?x=1&amp;y=2" alt="A &quot;b&quot;" width="600" height="w" style="s">'
                          '<img src="//cdn.example/p.png"><img src="/ui/api/x"><img src="data:image/png;base64,AA"><img src="javascript:x">'
                          '<img src="https://t.example/o.gif" width="1"><img src="https://a4d65a79.open.convertkit-mail4.com/o">'
                          '<img src="https://us1.list-manage.com/track/open.php?u=1"><img src="https://e.example/wf/open?upn=1">'
                          '<img src="https://img.example/pixel-art.png" alt="kept">')
    assert html.image_urls(clean) == {html.image_key("https://img.example/a.png?x=1&y=2"): "https://img.example/a.png?x=1&y=2",
                                      html.image_key("https://img.example/pixel-art.png"): "https://img.example/pixel-art.png"}
    assert 'width="600"' in clean and "height" not in clean  # a size only as digits


@pytest.mark.parametrize("size", ["²", "9" * 5000, "١٢", "-1", "1e3"])
def test_a_size_that_isnt_plain_digits_is_dropped_without_raising(size):
    clean = html.sanitize(f'<img src="https://img.example/a.png" width="{size}" height="{size}">')  # a raise would stall the sync
    assert clean == '<img src="https://img.example/a.png">'


def test_img_inside_an_attribute_is_text_not_an_image():
    """Pins nh3's serialisation (it escapes < and > in values): an upgrade that changes it fails here, not in production."""
    clean = html.sanitize('<a href="https://e.example/?q=<img src=https://e.example/x.png>" >t</a>'
                          '<p><img src="https://img.example/a.png" alt="<img src=https://e.example/y.png>"></p>')
    assert list(html.image_urls(clean).values()) == ["https://img.example/a.png"]
    assert html.with_images(clean, None) == '<a href="https://e.example/?q=&lt;img src=https://e.example/x.png&gt;" rel="noopener noreferrer">t</a><p></p>'


def test_served_images_point_at_loams_copy_and_an_alt_text_cant_break_out():
    clean = html.sanitize('<img src="https://img.example/a.png" alt="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;">')
    key = html.image_key("https://img.example/a.png")
    assert html.with_images(clean, "/ui/api/reading/images/d") == \
        f'<img src="/ui/api/reading/images/d/{key}" alt="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;">'
    assert html.with_images(clean, None) == ""


# --- where loam connects --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("address", ["127.0.0.1", "127.0.0.11", "10.0.0.5", "172.18.0.5", "192.168.1.2", "100.64.0.1", "169.254.169.254",
                                     "0.0.0.0", "224.0.0.1", "::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1", "fd00::1", "fe80::1"])
def test_only_public_addresses(address):
    assert not public(address)


def test_public_addresses_pass():
    assert public("93.184.216.34") and public("2606:4700::1")


def test_a_photo_is_fetched_from_the_vetted_address_by_name_and_kept(images, web):
    found = get(images, "https://img.example/photo.png")
    assert found and found[1] == "image/png" and found[0].read_bytes() == PHOTO  # the type its bytes say, not the header's
    request = web.seen[-1]
    assert (request.url.host, request.headers["host"], request.extensions["sni_hostname"]) == ("93.184.216.34", "img.example", "img.example")
    assert request.headers["accept-encoding"] == "identity" and "cookie" not in request.headers and "referer" not in request.headers
    n = len(web.seen)
    assert get(images, "https://img.example/photo.png")[0] == found[0] and len(web.seen) == n  # the copy, not fetched again


def test_each_address_in_turn(images, web):
    assert get(images, "https://v6.example/photo.png")
    assert [r.url.host for r in web.seen] == ["2606:4700::1", "93.184.216.34"]


@pytest.mark.parametrize("url", ["https://automation/webhook/x", "http://inside.example/photo.png", "https://multicast.example/p.png",
                                 "https://nat64.example/p.png", "https://mapped.example/p.png", "https://img.example:8443/photo.png",
                                 "ftp://img.example/photo.png", "https://user:pw@img.example/photo.png", "not a url"])
def test_refused_without_connecting_and_never_again(images, web, url):
    assert get(images, url) is None and web.seen == []
    assert images._skip[html.image_key(url)] == float("inf")


@pytest.mark.parametrize("literal", ["2130706433", "0x7f.1", "0177.0.0.1", "127.1"])
def test_literal_forms_are_judged_by_what_getaddrinfo_says(literal):
    addresses = asyncio.run(system_resolve(literal, 80))  # no network: the resolver reads a literal itself
    assert addresses == ["127.0.0.1"] and not any(map(public, addresses))


def test_an_international_name_is_resolved_and_asked_for_as_punycode(images, web):
    assert get(images, "https://straße.example/photo.png")  # IDNA 2008: not strasse.example, which is someone else
    assert (web.seen[-1].headers["host"], web.seen[-1].extensions["sni_hostname"]) == ("xn--strae-oqa.example", "xn--strae-oqa.example")


def test_a_connect_timeout_moves_on_to_the_next_address(images, web):
    assert get(images, "https://slow6.example/photo.png")
    assert [r.url.host for r in web.seen] == ["2606:4700::2", "93.184.216.34"]


@pytest.mark.parametrize("location", ["http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "gopher://img.example/x",
                                      "https://img.example:8080/photo.png", "https://automation/webhook/x", "https://xn--ss-/x"])
def test_a_redirect_is_checked_like_the_first_address(images, web, location):
    web.pages["/r"] = lambda: httpx.Response(302, headers={"Location": location})
    assert get(images, "https://img.example/r") is None
    assert [r.url.path for r in web.seen] == ["/r"]


def test_redirects_within_reason_are_followed(images, web):
    web.pages["/r"] = lambda: httpx.Response(301, headers={"Location": "/photo.png"})
    assert get(images, "https://img.example/r")
    for n in range(4):
        web.pages[f"/loop{n}"] = lambda n=n: httpx.Response(302, headers={"Location": f"/loop{n + 1}"})
    assert get(images, "https://img.example/loop0") is None


@pytest.mark.parametrize("body, retried", [(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', True),
                                           (b"<html>a CDN's challenge page</html>", True), (PHOTO + b"\x00" * reading_images.MAX_BYTES, False)])
def test_only_a_real_image_under_10_mb(images, web, body, retried):
    web.pages["/x"] = body
    url = "https://img.example/x"
    assert get(images, url) is None and not images.path(html.image_key(url)).exists()
    assert (images._skip[html.image_key(url)] < float("inf")) == retried  # not an image now: after a day; too big: never


def test_a_trickling_server_hits_the_time_limit_and_is_tried_again_after_a_day(images, web, monkeypatch):
    monkeypatch.setattr(reading_images, "TOTAL_S", 0.2)

    async def slow():
        yield PHOTO[:8]
        await asyncio.sleep(5)
        yield PHOTO[8:]
    web.pages["/slow"] = lambda: httpx.Response(200, content=slow())
    url = "https://img.example/slow"
    assert get(images, url) is None
    assert 0 < images._skip[html.image_key(url)] < float("inf")
    web.pages["/slow"] = PHOTO
    assert get(images, url) is None  # within the day: not tried
    images._skip.clear()
    assert get(images, url)


def test_a_failed_write_leaves_nothing_behind(images, monkeypatch):
    def full(self, data):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(reading_images.Path, "write_bytes", full)
    assert get(images, "https://img.example/photo.png") is None
    assert list(images.folder.iterdir()) == []


def test_part_files_a_crash_left_go_after_an_hour_and_dont_count(images, web):
    import os
    images.folder.mkdir(parents=True)
    old, new = images.folder / ".part-a-1", images.folder / ".part-b-2"
    old.write_bytes(b"x" * 100)
    new.write_bytes(b"x" * 100)
    os.utime(old, (1, 1))
    assert get(images, "https://img.example/photo.png")
    assert not old.exists() and new.exists()


def test_the_least_recently_used_go_before_the_cap_is_passed(tmp_path, web):
    images = Images(tmp_path / "c", 2 * len(PHOTO) + 10, transport=web.transport, resolve=resolve)
    for name in ("a", "b", "c"):
        web.pages[f"/{name}.png"] = PHOTO
    a, b = (get(images, f"https://img.example/{n}.png")[0] for n in ("a", "b"))
    import os
    os.utime(b, (1, 1))  # b is older than a now
    get(images, "https://img.example/c.png")
    assert a.exists() and not b.exists()
    assert sum(p.stat().st_size for p in images.folder.iterdir()) <= images.cap_bytes


def test_image_types_by_their_bytes():
    assert image_type(PHOTO) == "image/png" and image_type(b"\xff\xd8\xff\xe0") == "image/jpeg" and image_type(b"GIF89a..") == "image/gif"
    assert image_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp" and image_type(b"\x00\x00\x00\x1cftypavif") == "image/avif"
    assert image_type(b"<svg") is None


# --- the route, and an article as served -----------------------------------------------------------------------------------


@pytest.fixture
def fake_web(app, web):
    app.state.reading_images.transport = web.transport
    app.state.reading_images.resolve = resolve
    return web


def test_the_article_points_at_loams_copies_and_the_route_serves_them(app, owner, mint, lib, conn, fake_web):
    text = library.text({"id": SLOW, "html_content": ARTICLE + '<p><img src="https://img.example/photo.png" alt="A photo" width="4" height="3"></p>'})
    with db.write(conn):
        store.store_item(conn, store.list_sources(conn, lib)[0], library.Library, text, text.remote_key)
    doc = owner.get(f"/ui/api/reading/documents/{SLOW}").json()
    key = html.image_key("https://img.example/photo.png")
    assert f'<img src="/ui/api/reading/images/{SLOW}/{key}" alt="A photo" width="4" height="3">' in doc["html"]
    assert "img.example" not in doc["html"]  # the address never reaches the browser

    res = owner.get(f"/ui/api/reading/images/{SLOW}/{key}")
    assert res.status_code == 200 and res.content == PHOTO and res.headers["content-type"] == "image/png"
    assert res.headers["x-content-type-options"] == "nosniff" and "immutable" in res.headers["cache-control"]

    other = html.image_key("https://img.example/not-in-this-article.png")
    missing = owner.get(f"/ui/api/reading/images/{SLOW}/{other}")
    assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"  # never an open proxy
    assert [r.url.path for r in fake_web.seen] == ["/photo.png"]
    broken = html.image_key("https://img.example/photo-gone.png")
    assert owner.get(f"/ui/api/reading/images/{SLOW}/{broken}").status_code == 404
    no_doc = owner.get(f"/ui/api/reading/images/01knowhere00000000000000/{key}")  # only an image itself is cached
    assert no_doc.status_code == 404 and no_doc.headers["cache-control"] == "no-store"

    assistant = bearer(app, mint("assistant", "write", "reading")["token"])  # an agent: no images, and no image route
    assert "<img" not in assistant.get(f"/api/v1/reading/documents/{SLOW}?format=html").json()["html"]
    assert assistant.get(f"/api/v1/reading/images/{SLOW}/{key}").status_code in (404, 405)
