"""Kindle's push (ADR 0034): the `kindle` kind, push tokens and push, Amazon's notebook read in loam.

The notebook's pages are neutral, hand-made fixtures shaped like Amazon's (tests/fixtures/kindle/): the library, a
book's first page with the next page's token, its last page with highlights placed by page, a book an import brought
too (tests/detached.py), Amazon's sign-in page and a layout loam doesn't know. Parsed by loam.integrations.kindle_notebook; pushed with a
push token to `POST /api/v1/integrations/{id}/push`, stored by the document-with-highlights shape
(loam.integrations.highlighted) in the library's source. The kit's contract (tests/kit.py) runs first; then what's
Kindle's own: the parser, adopting an imported book without doubling, your edits winning, the deleted marks and their
guard, what you deleted staying deleted, and the push's limits and errors."""

import dataclasses
import json
import re
import time
from pathlib import Path
from typing import Literal

import pytest
from pydantic import Field, create_model

from detached import BOOKS, WAY, bring_books, book
from kit import API, UI, PushContract, library_state, make_pushing, push_all, pusher
from loam import highlights
from loam.integrations import core, highlighted, kindle_notebook as notebook
from loam.integrations.core import Unreadable

FIXTURES = Path(__file__).parent / "fixtures" / "kindle"
HOST = "read.amazon.com"
LIBRARY = f"https://{HOST}/notebook"
GARDEN_1 = notebook.page_url(HOST, "B0KINDLE02")
GARDEN_2 = notebook.page_url(HOST, "B0KINDLE02", "PAGE2-TOKEN-b0kindle02", "limit-state-1")
ATTENTION = notebook.page_url(HOST, "B0EXAMPLE1")
R = f"{UI}/reading"
ULID = re.compile(r"^[0-9a-z]{26}$")
GARDEN = ["A garden is a conversation that lasts for years.", "Weeds are only plants out of place.", "Patience is a tool, not a virtue.",
          "Leave one corner wild."]


def page(name: str) -> str:
    return (FIXTURES / name).read_text()


def drop(html: str, row: str) -> str:
    """The page without one annotation's row."""
    lines = html.split("\n")
    start = next(i for i, line in enumerate(lines) if f'<div id="{row}"' in line)
    indent = lines[start][: len(lines[start]) - len(lines[start].lstrip())]
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == f"{indent}</div>")
    return "\n".join(lines[:start] + lines[end + 1:])


def withhold(html: str, row: str) -> str:
    """The page with one highlight past the book's export limit: Amazon's warning where its passage was."""
    lines = html.split("\n")
    start = next(i for i, line in enumerate(lines) if f'<div id="{row}"' in line)
    at = next(i for i in range(start, len(lines)) if '<span id="highlight"' in lines[i])
    indent = lines[at][: len(lines[at]) - len(lines[at].lstrip())]
    lines[at] = (f'{indent}<div class="a-box a-alert-inline a-alert-inline-warning kp-notebook-highlight-empty-text"><div class="a-box-inner'
                 ' a-alert-container"><i class="a-icon a-icon-alert"></i><div class="a-alert-content">An example of a highlight that isn\'t'
                 ' shown.</div></div></div>')
    return "\n".join(lines)


def push(url: str, html: str) -> dict:
    return {"url": url, "html": html}


def garden(first: str | None = None, second: str | None = None) -> list[dict]:
    return [push(GARDEN_1, first or page("garden-1.html")), push(GARDEN_2, second or page("garden-2.html"))]


class TestKindleContract(PushContract):
    kind = "kindle"
    edited_note = "Changed on the Kindle."
    dropped_passage = "Leave one corner wild."

    def sync(self, variant: str) -> list[dict]:
        first, second = page("garden-1.html"), page("garden-2.html")
        if variant == "edited":
            first = first.replace("Say this at the allotment &amp; mean it.", self.edited_note)
        if variant == "dropped":
            second = drop(second, "QTEXAMPLE0205")
        return [push(LIBRARY, page("library.html")), *garden(first, second), push(ATTENTION, page("attention.html"))]


@pytest.fixture
def conn(settings, app):
    from contextlib import closing
    from loam import db
    with closing(db.connect(settings.db_path)) as c:
        yield c


@pytest.fixture
def kindle(owner, app):
    """(integration id, its push client)."""
    iid, token = make_pushing(owner, "kindle", "Kindle")
    with pusher(app, token) as client:
        yield iid, client


def books(owner) -> dict[str, dict]:
    return {d["title"]: d for d in owner.get(f"{R}/documents?highlighted=true&books=true").json()["documents"]}


def highlights_of(owner, doc_id: str) -> list[dict]:
    return owner.get(f"{R}/documents/{doc_id}").json()["highlights"]


def origin(conn, way: str, key: str) -> str | None:
    row = conn.execute("SELECT item_key FROM reading_origin WHERE way = ? AND natural_key = ?", (way, key)).fetchone()
    return row[0] if row else None


def log(owner, iid: int) -> list[dict]:
    return owner.get(f"{UI}/integrations/{iid}").json()["log"]


# --- the notebook, read --------------------------------------------------------------------------------------------------


def test_the_library_page_names_each_book_and_nothing_it_links_to():
    found = notebook.read(page("library.html"), notebook.address(LIBRARY))
    assert found == notebook.LibraryPage(("B0EXAMPLE1", "B0KINDLE02", "B0KINDLE03"))  # its script's markup isn't parsed


def test_a_book_page_has_its_book_its_highlights_and_the_next_page():
    first = notebook.read(page("garden-1.html"), notebook.address(GARDEN_1))
    assert (first.asin, first.token, first.next, first.limit_state) == ("B0KINDLE02", None, "PAGE2-TOKEN-b0kindle02", "limit-state-1")
    assert (first.title, first.author, first.cover_url) == ("The Patient Garden", "Ivo Sample", "https://images.example/kindle/b0kindle02-large.jpg")
    assert first.annotations == (  # the note alone, with no passage, isn't a highlight; a script's text is never a passage
        notebook.Annotation("A garden is a conversation that lasts for years.", "Say this at the allotment & mean it.", 314, "location"),
        notebook.Annotation("Weeds are only plants out of place.", "", 1207, "location"))
    last = notebook.read(page("garden-2.html"), notebook.address(GARDEN_2))
    assert (last.token, last.next, last.title) == ("PAGE2-TOKEN-b0kindle02", None, None)
    assert [(a.location, a.location_type) for a in last.annotations] == [(2480, "location"), (140, "page")]  # its Kindle location, else the page
    assert notebook.key("B0KINDLE02", last.annotations[1]).startswith("hl:B0KINDLE02:page:140:")


@pytest.mark.parametrize("name, code, attention", [("signed-out.html", "signed_out", False), ("changed-layout.html", "unreadable", True)])
def test_a_page_loam_cant_read_says_why(name, code, attention):
    with pytest.raises(Unreadable) as refused:
        notebook.read(page(name), notebook.address(LIBRARY))
    assert (refused.value.code, refused.value.attention) == (code, attention)


def test_a_book_page_whose_rows_changed_breaks_loudly_not_as_no_highlights():
    changed = page("garden-1.html").replace('id="highlight"', 'id="passage"').replace('id="note"', 'id="remark"')
    with pytest.raises(Unreadable, match="Amazon's notebook changed"):
        notebook.read(changed, notebook.address(GARDEN_1))
    with pytest.raises(Unreadable, match="next-page token"):
        notebook.read(page("garden-1.html").replace("kp-notebook-annotations-next-page-start", "next-start"), notebook.address(GARDEN_1))
    with pytest.raises(Unreadable, match="another book's"):
        notebook.read(page("garden-1.html"), notebook.address(ATTENTION))
    for name, url in (("garden-1.html", GARDEN_1), ("garden-2.html", GARDEN_2)):  # the passage renamed alone: every row's
        with pytest.raises(Unreadable, match="no passage, no note and no export-limit warning"):  # empty note left, not "no highlights"
            notebook.read(page(name).replace('id="highlight"', 'id="passage"'), notebook.address(url))


def test_a_later_page_is_the_rows_alone_and_its_book_the_addresss():
    """Amazon's real later page (2026-11-08): the two inputs, then the rows, with no pane, ASIN, title or cover around
    them. Read with or without the pane's hidden last row. A fragment without a row, one whose rows moved into a
    wrapper, or one on a first page's address, is still a page loam doesn't know."""
    fragment = page("garden-2.html")
    assert "kp-notebook-annotations" not in fragment.replace("kp-notebook-annotations-next-page-start", "")
    whole = notebook.read(fragment, notebook.address(GARDEN_2))
    assert (whole.asin, whole.token, whole.next, whole.limit_state, whole.withheld) == (
        "B0KINDLE02", "PAGE2-TOKEN-b0kindle02", None, "limit-state-1", 0)
    assert [a.passage for a in whole.annotations] == GARDEN[2:]
    no_end = fragment.replace('<div id="QTEXAMPLEEND" class="a-row aok-hidden"></div>', "")
    assert notebook.read(no_end, notebook.address(GARDEN_2)) == whole
    in_pane = notebook.read(f'<div id="kp-notebook-annotations" class="a-row">{fragment}</div>', notebook.address(GARDEN_2))
    assert in_pane == whole  # as loam read it before
    rows_at = fragment.index('<div id="QTEXAMPLE0204"')
    wrapped = f'{fragment[:rows_at]}<div id="kp-notebook-annotations-page">{fragment[rows_at:]}</div>'
    for html in (wrapped, wrapped.replace('id="note"', 'id="remark"')):  # never its first highlight alone, notes or none
        with pytest.raises(Unreadable, match="several annotations"):
            notebook.read(html, notebook.address(GARDEN_2))
    rowless = drop(drop(no_end, "QTEXAMPLE0204"), "QTEXAMPLE0205")
    for html in (rowless, f"<html><body><main>{fragment}</main></body></html>"):  # no rows; rows that aren't the page's own
        with pytest.raises(Unreadable, match="isn't a book's highlights"):
            notebook.read(html, notebook.address(GARDEN_2))
    with pytest.raises(Unreadable, match="isn't a book's highlights"):  # a first page still has its pane
        notebook.read(fragment, notebook.address(GARDEN_1))


def test_the_real_notebooks_page_reads_its_last_hidden_row_as_no_annotation_and_its_caption_as_no_author():
    """The check against Amazon's real notebook: every page's pane ends with a hidden row with no ids in it, which
    an earlier change read as an annotation it didn't know; the first page's caption ("Your Kindle Notes For:") comes before the
    title, and the author is the line after it; the ASIN is in #kp-notebook-asin."""
    first = notebook.read(page("garden-1.html"), notebook.address(GARDEN_1))
    assert (first.asin, first.author, len(first.annotations)) == ("B0KINDLE02", "Ivo Sample", 2)
    assert 'class="a-row aok-hidden"></div>' in page("garden-1.html")
    with_text = page("garden-1.html").replace('<div id="QTEXAMPLEEND" class="a-row aok-hidden"></div>',
                                              '<div id="QTEXAMPLEEND" class="a-row aok-hidden"><span class="a-size-base">The end</span></div>')
    assert notebook.read(with_text, notebook.address(GARDEN_1)).annotations == first.annotations
    unmarked = drop(page("garden-1.html"), "QTEXAMPLE0201").replace(
        '<div id="QTEXAMPLEEND" class="a-row aok-hidden"></div>',
        '<div id="QTEXAMPLE0299" class="a-row a-spacing-base"><div id="highlight-QTEXAMPLE0299" class="a-row"></div></div>')
    with pytest.raises(Unreadable, match="no highlight and no note"):  # a row of an annotation's, with neither: loudly
        notebook.read(unmarked, notebook.address(GARDEN_1))
    renamed = page("garden-1.html")  # the review: Amazon's rows under ids loam doesn't know break loudly, never as none
    for old, new in [('id="highlight', 'id="kp-hl'), ('id="note', 'id="kp-nt'), ('id="annotationHighlightHeader"', 'id="kp-hh"'),
                     ('id="annotationNoteHeader"', 'id="kp-nh"'), ('id="kp-annotation-location"', 'id="kp-loc"')]:
        renamed = renamed.replace(old, new)
    with pytest.raises(Unreadable, match="no highlight and no note"):
        notebook.read(renamed, notebook.address(GARDEN_1))
    shown = page("garden-1.html").replace('class="a-row aok-hidden"></div>', 'class="a-row"></div>')
    with pytest.raises(Unreadable, match="no highlight and no note"):  # the filler row, no longer hidden: not skipped
        notebook.read(shown, notebook.address(GARDEN_1))


def test_a_next_page_token_as_long_as_amazons_is_answered_whole(kindle, conn):
    """The check: a real next-page token is 587 characters, more than the 500 an earlier change took."""
    iid, client = kindle
    token = ("Ab+/9=_-" * 80)[:587]
    [answer] = push_all(client, iid, [push(GARDEN_1, page("garden-1.html").replace("PAGE2-TOKEN-b0kindle02", token))])
    following = notebook.page_url(HOST, "B0KINDLE02", token, "limit-state-1")
    assert following in answer["fetch"]
    assert notebook.address(following).token == token
    push_all(client, iid, [push(following, page("garden-2.html"))])
    listing = conn.execute("SELECT expect, broken FROM reading_listing WHERE way = 'kindle'").fetchone()
    assert tuple(listing) == (None, 0)  # the second page was the one the first named: the listing ended whole
    printable = "".join(map(chr, range(0x21, 0x7f)))  # every character a token may have, encoded and back
    assert notebook.address(notebook.page_url(HOST, "B0KINDLE02", printable, printable)) == notebook.Address(HOST, "B0KINDLE02", printable, printable)
    longest = notebook.page_url(HOST, "B0KINDLE02", "/" * 2048, "/" * 2048)  # each character encoded as three
    [answer] = push_all(client, iid, [push(GARDEN_1, page("garden-1.html").replace("PAGE2-TOKEN-b0kindle02", "/" * 2048)
                                           .replace('value="limit-state-1"', f'value="{"/" * 2048}"'))])
    assert answer["fetch"] == [longest] and len(longest) > 12_000
    push_all(client, iid, [push(longest, page("garden-2.html"))])  # loam takes back the longest address it answers
    with pytest.raises(Unreadable):
        notebook.address(notebook.page_url(HOST, "B0KINDLE02", "x" * 2049))


@pytest.mark.parametrize("url", ["http://read.amazon.com/notebook", "https://read.amazon.example/notebook", "https://amazon.com/notebook",
                                 "https://read.amazon.com:8443/notebook", "https://me:pw@read.amazon.com/notebook", "https://read.amazon.com/other",
                                 "https://read.amazon.com/notebook?asin=../../x", "https://read.amazon.com/notebook?asin=B0KINDLE02&token=a%20b",
                                 "javascript:alert(1)", "https://read.amazon.com/ap/signin"])
def test_only_amazons_notebook_over_https_is_read(url):
    with pytest.raises(Unreadable) as refused:
        notebook.address(url)
    assert refused.value.attention is False


def test_a_page_of_more_elements_than_a_notebook_ever_has_is_refused_and_stray_end_tags_cost_nothing():
    with pytest.raises(Unreadable, match="more than"):
        notebook.parse_html("<b>" * (notebook.NODES_MAX + 1))
    started = time.monotonic()
    root = notebook.parse_html("<b>" * 100_000 + "</i>" * 400_000 + "<p>after</p>")  # 2 MB of stray end tags: linear, not quadratic
    assert time.monotonic() - started < 5 and root.find(tag="p").text() == "after"


# --- a push ---------------------------------------------------------------------------------------------------------------


def test_the_library_answers_each_books_first_page_and_a_book_its_next(owner, kindle, conn):
    iid, client = kindle
    before = library_state(conn)
    [answer] = push_all(client, iid, [push(LIBRARY, page("library.html"))])
    assert answer == {"fetch": [ATTENTION, GARDEN_1, notebook.page_url(HOST, "B0KINDLE03")]}  # loam's addresses, never the page's links
    assert library_state(conn) == before
    first, last = push_all(client, iid, garden())
    assert first == {"fetch": [GARDEN_2]} and last == {"fetch": []}

    book = books(owner)["The Patient Garden"]
    assert ULID.match(book["id"]) and book["highlights_only"] and book["author"] == "Ivo Sample" and book["location"] == "archive"
    hls = highlights_of(owner, book["id"])
    assert [h["content"] for h in hls] == [GARDEN[3], GARDEN[0], GARDEN[1], GARDEN[2]]  # by location (page 140 has no Kindle location)
    assert all(ULID.match(h["id"]) and "removed_at" not in h for h in hls)
    assert hls[1]["notes"] == "Say this at the allotment & mean it."
    assert origin(conn, "kindle", "B0KINDLE02") == f"doc:{book['id']}"
    assert [r["message"] for r in log(owner, iid)] == ["“The Patient Garden”: 2 highlights added", "“The Patient Garden” (new): 2 highlights added"]
    integration = owner.get(f"{UI}/integrations/{iid}").json()
    assert (integration["health"], integration["next_run_at"], integration["ways_in"], integration["signin"]) == ("ok", None, ["push"], "push_token")
    assert not owner.get(f"{R}/documents").json()["documents"]  # never the Reader's Inbox


def test_a_later_page_of_a_book_loam_hasnt_starts_its_listing_again(owner, kindle, conn):
    iid, client = kindle
    before = library_state(conn)
    [answer] = push_all(client, iid, [push(GARDEN_2, page("garden-2.html"))])
    assert answer == {"fetch": [GARDEN_1]} and library_state(conn) == before


def test_an_imported_book_is_adopted_by_its_asin_and_nothing_doubles(owner, kindle, conn):
    """The open point (a): a highlight the import brought is the one Kindle lists (its passage at its place, whitespace
    aside), its favorite, Not again and note kept; a note loam doesn't have comes from Kindle; nothing is copied."""
    bring_books(conn)
    iid, client = kindle
    attention = books(owner)["A Field Guide to Attention"]
    was = {h["content"]: h for h in highlights_of(owner, attention["id"])}
    excluded = owner.get(f"{R}/review/excluded?document_id={attention['id']}").json()["highlight_ids"]

    push_all(client, iid, [push(ATTENTION, page("attention.html"))])
    assert set(books(owner)) == {"A Field Guide to Attention", "Notes on Gardening", "Words Worth Keeping"}  # the same book
    now = {h["content"]: h for h in highlights_of(owner, attention["id"])}
    assert len(now) == 4 and {c: now[c]["id"] for c in was} == {c: h["id"] for c, h in was.items()}  # the same highlights, one new
    start, quiet, rarest, rest = (now[c] for c in ("Start where the noise is lowest.", "A quiet hour is built, not found.",
                                                    "Attention is the rarest form of generosity.", "Rest is part of the work."))
    assert start["notes"] == "try this"  # yours stays: Kindle's "from the Kindle" doesn't replace it
    assert quiet["notes"] == "a note the import never had"  # loam had none: Kindle's fills it
    assert rarest["favorite"] and owner.get(f"{R}/review/excluded?document_id={attention['id']}").json()["highlight_ids"] == excluded
    assert ULID.match(rest["id"]) and rest["location"] == 3015
    for c, h in now.items():
        assert origin(conn, "kindle", notebook.key("B0EXAMPLE1", notebook.Annotation(c, "", h["location"], "location"))) == f"hl:{h['id']}"
    assert [r["message"] for r in log(owner, iid)] == ["“A Field Guide to Attention”: 1 highlight added, 1 updated"]

    before = library_state(conn)
    push_all(client, iid, [push(ATTENTION, page("attention.html"))])
    assert library_state(conn) == before and len(log(owner, iid)) == 1


def test_your_note_wins_and_kindles_reaches_loam_only_while_yours_is_its_last(owner, kindle, conn):
    iid, client = kindle
    push_all(client, iid, garden())
    book = books(owner)["The Patient Garden"]
    note = lambda: next(h["notes"] for h in highlights_of(owner, book["id"]) if h["content"] == GARDEN[0])  # noqa: E731
    first = next(h for h in highlights_of(owner, book["id"]) if h["content"] == GARDEN[0])

    changed = page("garden-1.html").replace("Say this at the allotment &amp; mean it.", "Second thoughts on the Kindle.")
    push_all(client, iid, garden(changed))
    assert note() == "Second thoughts on the Kindle."  # loam had Kindle's last: it follows

    assert owner.patch(f"{R}/highlights/{first['id']}", json={"notes": "Mine, in loam."}).status_code == 200
    push_all(client, iid, garden(changed.replace("Second thoughts", "Third thoughts")))
    assert note() == "Mine, in loam."  # yours wins, whatever Kindle says next
    push_all(client, iid, garden(changed.replace("Second thoughts", "Fourth thoughts")))
    assert note() == "Mine, in loam."


def test_a_highlight_gone_from_kindle_is_marked_out_of_review_and_back_when_it_returns(owner, kindle, conn):
    iid, client = kindle
    push_all(client, iid, garden())
    book = books(owner)["The Patient Garden"]
    push_all(client, iid, garden(drop(page("garden-1.html"), "QTEXAMPLE0202")))
    hls = {h["content"]: h for h in highlights_of(owner, book["id"])}
    assert len(hls) == 4 and hls[GARDEN[1]]["removed_from"] == "Kindle" and hls[GARDEN[1]]["removed_at"]
    assert all("removed_at" not in h for c, h in hls.items() if c != GARDEN[1])
    gone = conn.execute("SELECT id FROM item WHERE remote_key = ?", (f"hl:{hls[GARDEN[1]]['id']}",)).fetchone()[0]
    assert gone not in {r["id"] for r in highlights.reviewable(conn)}
    assert "1 marked deleted on Kindle" in log(owner, iid)[0]["message"]

    push_all(client, iid, garden())
    assert "removed_at" not in {h["content"]: h for h in highlights_of(owner, book["id"])}[GARDEN[1]]
    assert gone in {r["id"] for r in highlights.reviewable(conn)}


@pytest.mark.parametrize("which", ["first", "later"])
def test_a_highlight_amazon_withholds_is_not_kept_nor_marked_deleted(owner, kindle, which):
    """Past a book's export limit Amazon shows a warning in place of a passage: not a highlight, and not one you
    deleted, so a page withholding any marks nothing in its book, on whichever page it is, again and again."""
    held = withhold(page("garden-2.html"), "QTEXAMPLE0204")
    read = notebook.read(held, notebook.address(GARDEN_2))
    assert ([a.passage for a in read.annotations], read.withheld) == ([GARDEN[3]], 1)
    iid, client = kindle
    push_all(client, iid, garden())
    book = books(owner)["The Patient Garden"]
    pages = garden(second=held) if which == "later" else garden(withhold(page("garden-1.html"), "QTEXAMPLE0201"))
    for _ in range(2):  # past the guard's second listing too
        push_all(client, iid, pages)
        assert [h["content"] for h in highlights_of(owner, book["id"]) if h.get("removed_at")] == []
    push_all(client, iid, garden(drop(page("garden-1.html"), "QTEXAMPLE0202")))  # withholding nothing: marks again
    assert [h["content"] for h in highlights_of(owner, book["id"]) if h.get("removed_at")] == [GARDEN[1]]


def test_a_listing_that_drops_more_than_half_or_is_empty_marks_only_what_the_last_one_missed_too(owner, kindle, conn):
    iid, client = kindle
    push_all(client, iid, garden())
    book = books(owner)["The Patient Garden"]
    only_one = drop(drop(drop(page("garden-1.html"), "QTEXAMPLE0202"), "QTEXAMPLE0201"), "QTEXAMPLE0203")
    short = drop(page("garden-2.html"), "QTEXAMPLE0205")
    removed = lambda: sorted(h["content"] for h in highlights_of(owner, book["id"]) if h.get("removed_at"))  # noqa: E731

    push_all(client, iid, garden(only_one, short))  # 3 of 4 gone at once: held back
    assert removed() == []
    push_all(client, iid, garden(only_one, short))  # and again: confirmed
    assert removed() == sorted([GARDEN[0], GARDEN[1], GARDEN[3]])

    push_all(client, iid, garden())  # all back
    assert removed() == []
    empty = page("garden-1.html").replace("PAGE2-TOKEN-b0kindle02", "")
    for row in ("QTEXAMPLE0201", "QTEXAMPLE0202", "QTEXAMPLE0203"):
        empty = drop(empty, row)  # the pane's inputs and its hidden last row stay, as on Amazon's
    push_all(client, iid, [push(GARDEN_1, empty)])  # an empty listing: held back
    assert removed() == []
    push_all(client, iid, [push(GARDEN_1, empty)])
    assert removed() == sorted(GARDEN)


def test_a_page_out_of_order_marks_nothing(owner, kindle, conn):
    iid, client = kindle
    push_all(client, iid, garden())
    book = books(owner)["The Patient Garden"]
    push_all(client, iid, [push(GARDEN_1, drop(page("garden-1.html"), "QTEXAMPLE0202"))])
    other = notebook.page_url(HOST, "B0KINDLE02", "SOME-OTHER-TOKEN", "limit-state-1")
    push_all(client, iid, [push(other, page("garden-2.html"))])
    assert not any(h.get("removed_at") for h in highlights_of(owner, book["id"]))


def test_what_you_deleted_in_loam_stays_deleted(owner, kindle, conn):
    """A highlight or a book you deleted never comes back by a push, nor one the import brought that you deleted, though
    Kindle knows it by a key of its own (its origin keeps its place); no id is made twice."""
    bring_books(conn)
    iid, client = kindle
    attention = books(owner)["A Field Guide to Attention"]
    quiet = next(h for h in highlights_of(owner, attention["id"]) if h["content"].startswith("A quiet hour"))
    assert owner.delete(f"{R}/highlights/{quiet['id']}").status_code == 204
    push_all(client, iid, [push(ATTENTION, page("attention.html"))])
    contents = [h["content"] for h in highlights_of(owner, attention["id"])]
    assert "A quiet hour is built, not found." not in contents and len(contents) == 3

    push_all(client, iid, garden())
    garden_book = books(owner)["The Patient Garden"]
    first = next(h for h in highlights_of(owner, garden_book["id"]) if h["content"] == GARDEN[0])
    assert owner.delete(f"{R}/highlights/{first['id']}").status_code == 204
    push_all(client, iid, garden())
    assert first["content"] not in [h["content"] for h in highlights_of(owner, garden_book["id"])]
    assert owner.delete(f"{R}/documents/{garden_book['id']}").status_code == 204
    before = library_state(conn)
    first_page, last_page = push_all(client, iid, garden())
    assert library_state(conn) == before and "The Patient Garden" not in books(owner)
    assert first_page == {"fetch": []} and last_page == {"fetch": []}  # a book you deleted isn't walked page by page


def test_a_second_editions_highlight_without_a_location_is_the_one_the_book_has(owner, conn, kindle):
    """The open point (b): the same passage, where one of the two has no location, is one highlight, by the import
    (a second edition of the ASIN) and by Kindle's push alike."""
    first = BOOKS[0].marks[0]
    second = book(106, "A Field Guide to Attention (2nd ed.)", "kindle", (dataclasses.replace(first, key="hl:6001", location=None),),
                  asin="B0EXAMPLE1")
    bring_books(conn, (*BOOKS, second))
    attention = books(owner)["A Field Guide to Attention"]
    hls = highlights_of(owner, attention["id"])
    assert [h["content"] for h in hls].count("Attention is the rarest form of generosity.") == 1
    assert origin(conn, WAY, "hl:6001") == origin(conn, WAY, "hl:1003")

    iid, client = kindle
    unplaced = page("attention.html").replace('<input type="hidden" name="" id="kp-annotation-location" value="845">', "") \
        .replace("Location:&nbsp;845", "")
    push_all(client, iid, [push(ATTENTION, unplaced)])
    assert [h["content"] for h in highlights_of(owner, attention["id"])].count("A quiet hour is built, not found.") == 1


def test_the_shape_matches_a_passage_without_a_location_to_one_with_it():
    held = [highlighted.Held("A passage.", 10, "hl:a"), highlighted.Held("Elsewhere.", None, "hl:b")]
    marks = [highlighted.Mark("1", "A  passage.", location=None), highlighted.Mark("2", "A passage.", location=99),
             highlighted.Mark("3", "Elsewhere.", location=5), highlighted.Mark("4", "New.", location=None), highlighted.Mark("5", "New.", location=7)]
    out, dupes = highlighted.copies(marks, held)
    assert [m.key for m in out] == ["2", "4"]  # the same passage at another location is its own
    assert [(m.key, h.key or h.mark) for m, h in dupes] == [("1", "hl:a"), ("3", "hl:b"), ("5", "4")]


def test_a_match_across_a_missing_location_is_one_to_one_and_two_unplaced_passages_are_two():
    """The review: a passage where exactly one side has a location matches once; neither placed never matches; and
    one a key of the way already matched across that gap (`claimed`) takes no other."""
    held = [highlighted.Held("So it goes.", None, "hl:rw")]
    marks = [highlighted.Mark("k1", "So it goes.", location=5000), highlighted.Mark("k2", "So it goes.", location=9000)]
    out, dupes = highlighted.copies(marks, held)
    assert [m.key for m in out] == ["k2"] and [(m.key, h.key) for m, h in dupes] == [("k1", "hl:rw")]
    twice = [highlighted.Mark("r1", "Twice.", notes="note one"), highlighted.Mark("r2", "Twice.", notes="note two")]
    assert [m.key for m in highlighted.copies(twice, [])[0]] == ["r1", "r2"]
    assert highlighted.copies(twice[:1], [highlighted.Held("Twice.", None, "hl:x")])[1] == []
    claimed = [highlighted.Held("So it goes.", None, "hl:rw", claimed=True)]
    assert [m.key for m in highlighted.copies(marks[1:], claimed)[0]] == ["k2"]
    assert highlighted.copies(marks[1:], [highlighted.Held("So it goes.", 9000, "hl:k", claimed=True)])[1][0][1].key == "hl:k"  # its place: always


def _row(row_id: str, location: int, passage: str, note: str = "") -> str:
    """One annotation's row, as the fixtures write it."""
    return (f'    <div id="{row_id}" class="a-row a-spacing-base">\n      <div class="a-column a-span10 kp-notebook-row-separator">\n'
            f'        <div class="a-row"><input type="hidden" name="" id="kp-annotation-location" value="{location}">'
            f'<span id="annotationHighlightHeader">Yellow highlight | Location:&nbsp;{location}</span></div>\n'
            f'        <div id="highlight-{row_id}" class="a-row kp-notebook-highlight"><span id="highlight">{passage}</span></div>\n'
            f'        <div id="note-{row_id}" class="a-row kp-notebook-note"><span id="note-label">Note:</span><span id="note">{note}</span></div>\n'
            '      </div>\n    </div>\n')


def _with_rows(html: str, *rows: str) -> str:
    at = html.index('    <div id="QTEXAMPLE0104"')
    return html[:at] + "".join(rows) + html[at:]


@pytest.mark.parametrize("apart", [False, True])
def test_an_imported_highlight_without_a_location_is_one_of_kindles_never_two(owner, kindle, conn, apart):
    """The review: the import brought "So it goes." without a location; Kindle lists it at 5000 and at 9000. The first
    is the imported highlight, the second one of its own with its note, whether they come in one push or two."""
    extra = dataclasses.replace(BOOKS[0].marks[0], key="hl:1005", content="So it goes.", location=None, favorite=False)
    bring_books(conn, (dataclasses.replace(BOOKS[0], marks=(*BOOKS[0].marks, extra)), *BOOKS[1:]))
    attention = books(owner)["A Field Guide to Attention"]
    imported = next(h for h in highlights_of(owner, attention["id"]) if h["content"] == "So it goes.")
    iid, client = kindle
    first, second = _row("QTEXAMPLE0105", 5000, "So it goes."), _row("QTEXAMPLE0106", 9000, "So it goes.", "the second time")
    if apart:
        push_all(client, iid, [push(ATTENTION, _with_rows(page("attention.html"), first))])
    push_all(client, iid, [push(ATTENTION, _with_rows(page("attention.html"), first, second))])
    both = {h["id"]: h for h in highlights_of(owner, attention["id"]) if h["content"] == "So it goes."}
    assert len(both) == 2 and imported["id"] in both
    [new] = [h for i, h in both.items() if i != imported["id"]]
    assert (new["location"], new["notes"]) == (9000, "the second time") and ULID.match(new["id"])
    assert origin(conn, "kindle", notebook.key("B0EXAMPLE1", notebook.Annotation("So it goes.", "", 5000, "location"))) == f"hl:{imported['id']}"
    before = library_state(conn)
    push_all(client, iid, [push(ATTENTION, _with_rows(page("attention.html"), first, second))])
    assert library_state(conn) == before


def test_two_unplaced_highlights_of_one_passage_in_an_imported_book_are_both_kept(owner, conn):
    """The review: an earlier change kept two location-less highlights of one passage with their own notes; so does this."""
    first = dataclasses.replace(BOOKS[0].marks[0], location=None, favorite=False, content="Twice.")
    twice = (dataclasses.replace(first, key="hl:1006", notes="note one"), dataclasses.replace(first, key="hl:1007", notes="note two"))
    bring_books(conn, (dataclasses.replace(BOOKS[0], marks=(*BOOKS[0].marks, *twice)), *BOOKS[1:]))
    attention = books(owner)["A Field Guide to Attention"]
    twice = [h["notes"] for h in highlights_of(owner, attention["id"]) if h["content"] == "Twice."]
    assert sorted(twice) == ["note one", "note two"]


def walk(client, iid: int, pages: dict[str, str], start: str, limit: int = 30) -> list[str]:
    """What the extension does: push each address loam answers, as long as it answers any. Fails if it never ends."""
    todo, done = [start], []
    while todo:
        url = todo.pop(0)
        assert len(done) < limit, f"the walk doesn't end: {done[-6:]}"
        done.append(url)
        if url in pages:
            todo += push_all(client, iid, [push(url, pages[url])])[0]["fetch"]
    return done


@pytest.mark.parametrize("start", [LIBRARY, GARDEN_1, GARDEN_2])
@pytest.mark.parametrize("first", ["notes only", "empty passages"])
def test_walking_the_fetch_answers_always_ends(owner, kindle, start, first):
    """The review: a first page with no highlight loam keeps, and a next page, still makes the book, so its next page
    finds it and the two never answer each other. From the library, the first page or the second."""
    iid, client = kindle
    one = drop(drop(page("garden-1.html"), "QTEXAMPLE0201"), "QTEXAMPLE0202") if first == "notes only" else \
        page("garden-1.html").replace("A garden is a conversation   that lasts for years.", "").replace(
            'Weeds are only plants <script>alert("no")</script>out of place.', "")
    walked = walk(client, iid, {LIBRARY: page("library.html"), GARDEN_1: one, GARDEN_2: page("garden-2.html")}, start)
    assert walked.count(GARDEN_1) <= 2 and walked.count(GARDEN_2) <= 2
    book = books(owner)["The Patient Garden"]
    assert [h["content"] for h in highlights_of(owner, book["id"])] == [GARDEN[3], GARDEN[2]]


def test_the_address_says_which_page_it_is():
    """The review: a library page that shows a book's highlights too is the library; a page that isn't what its
    address says is one loam doesn't know."""
    both = page("library.html").replace('<div id="annotation-section" class="a-column a-span8 a-span-last"></div>',
                                         f'<div id="annotation-section">{page("garden-1.html")}</div>')
    assert notebook.read(both, notebook.address(LIBRARY)) == notebook.LibraryPage(("B0EXAMPLE1", "B0KINDLE02", "B0KINDLE03"))
    with pytest.raises(Unreadable, match="isn't the notebook's library"):
        notebook.read(page("garden-1.html"), notebook.address(LIBRARY))
    with pytest.raises(Unreadable, match="isn't a book's highlights"):
        notebook.read(page("library.html"), notebook.address(GARDEN_1))


# --- limits and errors ----------------------------------------------------------------------------------------------------


def test_a_page_loam_cant_read_is_422_logged_and_needs_attention_until_one_reads(owner, kindle):
    iid, client = kindle
    bad = client.post(f"{API}/integrations/{iid}/push", json=push(LIBRARY, page("changed-layout.html")))
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unreadable"
    got = owner.get(f"{UI}/integrations/{iid}").json()
    assert got["health"] == "needs_attention" and got["attention"] and "Amazon's notebook changed" in got["log"][0]["message"]
    assert got["log"][0]["trigger"] == "push" and got["log"][0]["outcome"] == "error"
    out = client.post(f"{API}/integrations/{iid}/push", json=push(LIBRARY, page("signed-out.html")))
    assert out.status_code == 422 and out.json()["error"]["code"] == "signed_out"
    assert owner.get(f"{UI}/integrations/{iid}").json()["log"][0]["outcome"] == "warning"
    push_all(client, iid, [push(LIBRARY, page("library.html"))])
    assert owner.get(f"{UI}/integrations/{iid}").json()["health"] == "ok"


def test_a_push_is_checked_before_its_read(kindle, conn):
    iid, client = kindle
    before = library_state(conn)
    huge = client.post(f"{API}/integrations/{iid}/push", content=json.dumps(push(GARDEN_1, "x" * (2 * 1024 * 1024))),
                       headers={"Content-Type": "application/json"})
    assert huge.status_code == 413 and "its JSON body" in huge.json()["error"]["message"]  # the limit is the body's, said so
    escaped = json.dumps(push(GARDEN_1, '"' * (1024 * 1024 + 1)))  # 1 MB of HTML, over 2 MB once JSON escapes it
    assert client.post(f"{API}/integrations/{iid}/push", content=escaped, headers={"Content-Type": "application/json"}).status_code == 413
    under = json.dumps(push(GARDEN_1, "x" * (2 * 1024 * 1024 - 1024)))  # just under it: read, and not a notebook page
    nearly = client.post(f"{API}/integrations/{iid}/push", content=under, headers={"Content-Type": "application/json"})
    assert nearly.status_code == 422 and nearly.json()["error"]["code"] == "unreadable"
    extra = client.post(f"{API}/integrations/{iid}/push", json=push(GARDEN_1, page("garden-1.html")) | {"script": "x"})
    assert extra.status_code == 422 and "script" in extra.json()["error"]["message"]
    for url in ("https://evil.example/notebook", "http://read.amazon.com/notebook?asin=B0KINDLE02"):
        elsewhere = client.post(f"{API}/integrations/{iid}/push", json=push(url, page("garden-1.html")))
        assert elsewhere.status_code == 422 and elsewhere.json()["error"]["code"] == "host"
    assert client.post(f"{API}/integrations/{iid}/push", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 422
    assert library_state(conn) == before


def test_loam_never_runs_a_kind_it_doesnt_pull(owner, kindle, app):
    iid, _ = kindle
    assert owner.post(f"{UI}/integrations/{iid}/sync").status_code == 422
    from contextlib import closing
    from loam import db
    from loam.integrations import store
    with closing(db.connect(app.state.settings.db_path)) as c:
        assert iid not in store.due_integrations(c)
    kinds = {k["kind"]: k for k in owner.get(f"{UI}/integrations/kinds").json()["kinds"]}
    assert (kinds["kindle"]["ways_in"], kinds["kindle"]["signin"], kinds["kindle"]["shapes"]) == (["push"], "push_token", ["document_with_highlights"])
    assert (kinds["ics"]["ways_in"], kinds["ics"]["signin"], kinds["granola"]["signin"]) == (["pull"], "secret", "held_login")


def test_push_tokens_only_for_a_kind_that_takes_pushes(owner):
    ics = owner.post(f"{UI}/integrations", json={"code": owner.code(), "kind": "ics", "name": "Cal", "config": {}, "secret_refs": {"url": "E2E_ICS_URL"}}).json()
    assert owner.post(f"{UI}/integrations/{ics['id']}/push-tokens").status_code == 422
    assert owner.post(f"{UI}/integrations", json={"kind": "kindle", "name": "Kindle"}).status_code == 201
    assert owner.post(f"{UI}/integrations", json={"kind": "kindle", "name": "Another"}).status_code == 422  # one: the library's


@pytest.mark.parametrize("broken, why", [
    ({"ways_in": frozenset({"push"})}, "pull"), ({"ways_in": frozenset({"mail"})}, "ways in"), ({"signin": "password"}, "sign-in"),
    ({"shapes": frozenset({"event"})}, "shapes"), ({"signin": "push_token"}, "push token"),
    ({"Config": create_model("Config", mode=(Literal["a", "b"], Field("a", json_schema_extra={"choices": {"a": "A"}})))}, "choices"),  # b unlabelled
])
def test_check_kind_holds_a_kind_to_its_declaration(broken, why):
    Broken = type("Broken", (core.KINDS["ics"],), broken)
    with pytest.raises(AssertionError, match=why):
        core.check_kind(Broken)
    Pushy = type("Pushy", (core.KINDS["kindle"],), {"push_limit": 0})
    with pytest.raises(AssertionError, match="size limit"):
        core.check_kind(Pushy)
    for unsaid in (None, 1, "no"):  # every push kind says whether it's rate_limited, as a bool
        with pytest.raises(AssertionError, match="rate_limited"):
            core.check_kind(type("Unsaid", (core.KINDS["kindle"],), {"rate_limited": unsaid}))


# --- the extension's setup and its check (docs/OPERATIONS.md J11) ---------------------------------------------------------------


def test_add_kindle_adds_it_once_switches_it_on_and_mints_a_token_for_each_browser(owner, app, conn):
    from loam import cli
    said = []
    assert cli.kindle_add(conn, said.append) == 0 and cli.kindle_add(conn, said.append) == 0
    (iid, first, token), (again, second, other) = (line.split("\t") for line in said)
    assert (iid, first, second) == (again, "added", "unchanged") and token != other
    assert all(re.fullmatch(r"loampush_[A-Za-z0-9]{32}", t) for t in (token, other))
    assert owner.patch(f"{UI}/integrations/{iid}", json={"enabled": False}).status_code == 200
    assert cli.kindle_add(conn, said.append) == 0 and said[-1].split("\t")[1] == "switched on"
    assert len(owner.get(f"{UI}/integrations/{iid}/push-tokens").json()["tokens"]) == 3
    with pusher(app, token) as client:
        assert push_all(client, int(iid), [push(LIBRARY, page("library.html"))])[0]["fetch"]


def saved(*pages: tuple[str, str], via: str = "background") -> str:
    return json.dumps({"via": via, "pages": [push(url, html) for url, html in pages]})


def checked(conn, text: str) -> tuple[int, list[str]]:
    from loam.integrations import kindle
    lines: list[str] = []
    return kindle.check(conn, text, lines.append), lines


def test_the_check_reads_the_pages_and_finds_kindles_locations_are_the_imported_ones_changing_nothing(conn):
    from loam.integrations import kindle
    bring_books(conn)
    before = library_state(conn)
    code, lines = checked(conn, saved((LIBRARY, page("library.html")), (ATTENTION, page("attention.html")), (GARDEN_1, page("garden-1.html"))))
    assert code == kindle.FINE and library_state(conn) == before
    assert lines[0].startswith("Read by a background fetch") and "The library: 3 books." in lines
    assert "  In loam: 3 at the same location, 0 the same passage where one has no location, 0 the same passage at another location,"\
           " 1 new on Kindle." in lines
    assert "  Not in loam yet: nothing to compare." in lines  # The Patient Garden
    assert lines[-2].startswith("Kindle's locations are the ones loam has (3 highlights") and "fixtures" in lines[-1]
    assert not any("Start where the noise" in line for line in lines)  # no passage is printed


def test_the_check_stops_a_sync_that_would_double_and_says_where_the_page_differs_from_the_fixtures(conn):
    from loam.integrations import kindle
    bring_books(conn)
    moved = page("attention.html").replace('value="845"', 'value="846"').replace("Location:&nbsp;845", "Location:&nbsp;846")
    code, lines = checked(conn, saved((ATTENTION, moved), via="tab"))
    assert code == kindle.MOVED and lines[0].startswith("Read from the notebook's open tab")
    assert "    Kindle's location 846, loam's 845" in lines and lines[-2].startswith("Kindle's locations aren't loam's for 1 highlights")

    unplaced = re.sub(r'<input type="hidden" name="" id="kp-annotation-location" value="[^"]+">', "", page("garden-1.html"))
    code, lines = checked(conn, saved((GARDEN_1, unplaced.replace("kp-notebook-cover-image-border", "cover"))))
    assert code == kindle.DIFFERS
    assert "  Differs from the fixtures: no cover where they have one." in lines and any("2 highlights without Kindle's hidden" in x for x in lines)

    code, lines = checked(conn, saved((LIBRARY, page("changed-layout.html")), (ATTENTION, moved)))
    assert code == kindle.UNREADABLE and lines[1].startswith("Page 1: loam can't read it")
    unreadable = page("attention.html").replace('id="highlight"', 'id="passage"').replace('id="note"', 'id="remark"')
    code, lines = checked(conn, saved((LIBRARY, page("library.html")), (ATTENTION, unreadable)))
    assert code == kindle.UNREADABLE and not any("No book here is one loam has" in x for x in lines)  # nothing was compared
    rowless = page("garden-1.html")
    for row in ("QTEXAMPLE0201", "QTEXAMPLE0202", "QTEXAMPLE0203"):
        rowless = drop(rowless, row)
    code, lines = checked(conn, saved((GARDEN_1, rowless)))  # never "loam reads your notebook" over a book read as empty
    assert code == kindle.DIFFERS and any("no annotation on its first page" in x for x in lines)
    with pytest.raises(ValueError, match="isn't the file"):
        checked(conn, json.dumps({"pages": []}))


def test_the_extensions_own_tests_pass():
    """extension/kindle's tests (node --test: the courier's loop and URL allow-list, with fakes for chrome and fetch),
    run with the suite, as test_scripts.test_shellcheck runs shellcheck; `make test-ext` runs them alone."""
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node isn't installed")
    folder = Path(__file__).resolve().parent.parent / "extension" / "kindle"
    tests = sorted(str(p.relative_to(folder)) for p in (folder / "test").glob("*.test.js"))
    assert tests
    result = subprocess.run([node, "--test", *tests], cwd=folder, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_check_warns_of_a_library_larger_than_one_sync_reads(conn):
    from loam.integrations import kindle
    courier = (Path(__file__).resolve().parent.parent / "extension" / "kindle" / "courier.js").read_text()
    assert f"export const MAX_PAGES = {kindle.SYNC_PAGES};" in courier  # one number, in two languages
    shelf = "".join(f'<div id="B{n:09d}" class="kp-notebook-library-each-book"></div>' for n in range(kindle.SYNC_PAGES - 1))
    library = f'<div id="kp-notebook-library">{shelf}</div>'
    code, lines = checked(conn, saved((LIBRARY, library)))
    assert code == kindle.FINE and f"The library: {kindle.SYNC_PAGES - 1} books." in lines  # the library and 199 first pages: 200
    code, lines = checked(conn, saved((LIBRARY, library), (GARDEN_1, page("garden-1.html"))))  # and a book with a second page
    assert code == kindle.DIFFERS and any(x.startswith("Your library takes at least 201 pages, more than the 200") for x in lines)
