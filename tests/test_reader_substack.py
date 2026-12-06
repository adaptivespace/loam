"""A Substack mail in the Reader is its post alone (ADR 0033). The Reader's inbox keeps a mail as it was sent; a
Substack mail wraps its post in a frame (the hidden preheader, View in browser, the publication's header, the post's
title, byline and cover again, the icons and READ IN APP; after it a call to upgrade, the icons again, the footer), and
often opens the post with a subscribe pitch above its first rule. A new mail comes in without them. Every mail loses
its hidden preheader. Anything that isn't a Substack mail in the frame this knows stays exactly as it was.

tests/fixtures/mail/substack-post.html is a synthetic mail with the shape of real ones (2026)."""

import re
import time
from pathlib import Path

import pytest

from detached import ARTICLE, NOW
from test_reader_inbox import HTML, mail
from loam import reading
from loam.integrations import html
from loam.integrations import reader_inbox as kind

RAW = (Path(__file__).parent / "fixtures" / "mail" / "substack-post.html").read_text()
FIRST = "The first frost came early this year, and it found the beds unready."
LAST = "Next week: the greenhouse, and what the cold did to it."
POST_IMAGES = ("frosted-beds_1456x970.jpeg", "straw-mulch_1200x800.jpeg")
FRAME = ("Twelve things the garden taught me", "View in browser", "The notes I forward to every new gardener", "Workshops are full",
         "sponsor-banner", "Frost notes, issue 12", "Example Gardener", "Nov 3", "author-portrait", "LucideHeart", "READ IN APP",
         "LucideArrowUpRight", "Hey there", "Subscribed", "LucideCheck", "P.S.", "You're currently a free subscriber", "Upgrade to paid",
         "Like", "Restack", "©", "1 Example Lane", "Unsubscribe", "Start writing", "͏")


def text(markup: str) -> str:
    return reading.passage(html.article_text(markup))


def post_of(markup: str) -> str:
    return html.substack_post(markup)


# --- a new mail -----------------------------------------------------------------------------------------------------


def test_a_substack_mail_comes_in_as_its_post_its_images_and_links_kept():
    letter = kind.newsletter(mail("Frost notes, issue 12", html=RAW, sender='"Frost Notes" <frostnotes@substack.com>'), NOW, NOW)
    words = text(letter.html)
    assert words.startswith(FIRST) and words.endswith(LAST)
    for gone in FRAME:
        assert gone not in letter.html, gone
    assert all(image in letter.html for image in POST_IMAGES) and letter.html.count("<img") == 2  # the post's, nothing else
    assert '<a href="https://substack.com/redirect/1a2b3c4d-0000-4000-8000-000000000005' in letter.html and "<strong>garlic</strong>" in letter.html
    assert "<h2>1. Cover the soil before you need to</h2>" in letter.html and "<figcaption>The beds at dawn" in letter.html
    assert letter.html.count("<hr>") == 1  # the post's own rule; the pitch's went with it
    # Its "view online" link is found in the whole mail, before the cut takes it.
    assert letter.url.startswith("https://substack.com/redirect/2/eyJlIjoiaHR0cHM6Ly9mcm9zdG5vdGVzLmV4YW1wbGUub3JnL3AvaXNzdWUtMTIifQ")
    assert letter.title == "Frost notes, issue 12"


def test_the_cut_doesnt_need_the_preheader_gone():
    """A mail whose preheader `sanitize(mail=True)` doesn't recognise keeps it as text; the cut finds the same post, once."""
    whole = html.sanitize(RAW)  # without mail=True: the <title> and the preheader stay, as text
    assert text(whole).startswith("Frost notes, issue 12 Twelve things the garden")
    assert text(post_of(whole)) == text(kind.newsletter(mail(html=RAW), NOW, NOW).html)
    assert post_of(post_of(whole)) == post_of(whole)  # cut once: nothing more goes


def test_the_cut_is_a_slice_of_the_sanitised_markup():
    """Element by element: what's kept is markup as nh3 writes it, and sanitising it again changes nothing."""
    clean = html.sanitize(RAW, mail=True)
    post = post_of(clean)
    pitch = re.search(r"<p><span>👋 .*?<div><hr></div>", clean, re.S)
    assert pitch and post in clean.replace(pitch.group(0), "") and html.sanitize(post) == post


# --- what isn't Substack's frame stays as it was ----------------------------------------------------------------------


LANG = '<div lang="de"><p title="Ein Titel">Guten Morgen, <abbr title="zum Beispiel">z. B.</abbr> heute.</p></div>'


@pytest.mark.parametrize("markup", [HTML, ARTICLE, html.sanitize(ARTICLE), LANG], ids=["mail", "imported", "imported-sanitised", "lang-title"])
def test_other_mail_imported_documents_and_saved_pages_are_unchanged(markup):
    clean = html.sanitize(markup)
    assert post_of(clean) == clean
    assert html.sanitize(markup, mail=True) == clean  # nothing hidden, no <title>: a mail is sanitised exactly as before
    assert 'lang="de"' in html.sanitize(LANG, mail=True) and 'title="Ein Titel"' in html.sanitize(LANG, mail=True)
    page = html.page(f"<html><head><title>T</title></head><body><article>{markup}</article></body></html>", "https://example.org/a")
    assert post_of(page.html) == page.html


READ_IN_APP = '<a href="https://open.substack.com/pub/other/p/x?utm_source=email&amp;utm_campaign=email-read-in-app">READ IN APP</a>'


def test_a_mail_that_quotes_a_read_in_app_link_is_unchanged():
    """Another newsletter that copied a Substack post's button: its own text stays, all of it."""
    words = " ".join(f"word{i}" for i in range(200))
    clean = html.sanitize(f"<div><div><p>Our own introduction, the mail's first paragraph.</p>{READ_IN_APP}</div><div><p>{words}</p></div>"
                          f"<div><p>The rest of it.</p></div></div>", mail=True)
    assert post_of(clean) == clean


def test_a_post_quoting_a_read_in_app_link_is_cut_once():
    """The frame goes on after the post (Like, Comment, Unsubscribe): a document cut already has none, so a copied
    READ IN APP inside the post never cuts it again."""
    quoted = (f"<div><p>A friend wrote about soil this week.</p>{READ_IN_APP}</div><div><p>{' '.join(['More of the post.'] * 60)}</p></div>")
    post = post_of(html.sanitize(RAW.replace("<p>Next week: the greenhouse", quoted + "<p>Next week: the greenhouse"), mail=True))
    assert text(post).startswith(FIRST) and "A friend wrote about soil" in post and post_of(post) == post


def test_a_substack_post_without_its_mail_frame_is_unchanged():
    """An imported document of Substack mail, or a Substack page saved: Substack's links, no READ IN APP."""
    body = re.search(r'<div class="post typography" dir="auto"><div class="body markup">.*?</div></div>', RAW, re.S).group(0)
    clean = html.sanitize(f"<div>{body}</div>")
    assert "substack.com/redirect" in clean and post_of(clean) == clean


def text_after_the_button(markup: str) -> str:
    """Words of the header's own right after READ IN APP, beside the button."""
    head, tail = markup.split("READ IN APP</span>", 1)
    return f"{head}READ IN APP</span>{tail.replace('</a>', '</a> or open it in your browser', 1)}"


def long_header(markup: str) -> str:
    """A header longer than any Substack's before READ IN APP."""
    return markup.replace('<div class="publication-header">', f'<div class="publication-header"><p>{"An introduction of the sender. " * 40}</p>')


@pytest.mark.parametrize("change, why", [
    # READ IN APP that isn't Substack's: not a Substack mail, so nothing to say
    (lambda m: m.replace("https://open.substack.com/pub/frostnotes/p/issue-12?", "https://open.example.org/pub/frostnotes/p/issue-12?"), None),
    # text of the header's own after READ IN APP, beside the button
    (text_after_the_button, "text after READ IN APP that isn't Substack's frame"),
    # a block after the button's that isn't the post's (a table row with a note): not two blocks side by side
    (lambda m: m.replace('</td></tr></tbody></table>\n</td></tr><tr><td>&nbsp;</td></tr>', '</td></tr></tbody></table>\n</td></tr><tr><td>A note after the button.</td></tr>'),
     "the header and the post aren't two blocks side by side"),
    # more around the post than a frame has: READ IN APP's container holds a long text after it
    (lambda m: m.replace('<div class="post-cta', f'<div><p>{"More of the issue that is not the frame. " * 60}</p></div><div class="post-cta'),
     "over 400 words around the post"),
    # no frame after the post: no Like, Comment or Unsubscribe of Substack's
    (lambda m: re.sub(r'<div class="post-cta.*?</div>\n<table class="email-ufi-2-bottom".*?<div class="footer.*?</div>\n</div>', "", m, flags=re.S),
     "no Like, Comment or Unsubscribe after the post"),
    # a header longer than any Substack's before READ IN APP
    (long_header, "over 150 words before READ IN APP"),
    # READ IN APP the last thing in the mail
    (lambda m: f"<div><p>From the publisher.</p>{READ_IN_APP}</div>", "nothing after READ IN APP"),
], ids=["not-substacks-link", "text-after-the-button", "a-row-after-the-button", "too-much-around", "no-frame-after", "long-header", "nothing-after"])
def test_a_frame_this_doesnt_know_leaves_the_mail_whole(change, why):
    """A missed cleanup is better than a lost paragraph. A Substack mail left whole says which guard kept it."""
    clean = html.sanitize(change(RAW), mail=True)
    assert post_of(clean) == clean and html.substack_cut(clean) == (clean, why)


@pytest.mark.parametrize("change", [
    lambda m: re.sub(r'<div class="subscription-widget-wrap">.*?</div></div>', "", m, flags=re.S),  # no call to subscribe
    lambda m: m.replace("<p><em>P.S.", f"<p>{'A long welcome before the post begins. ' * 30}</p><p><em>P.S."),  # longer than a pitch
    lambda m: m.replace("<div><hr></div>\n<p>The first frost", "<p>The first frost", 1),  # no rule after it
    # a link that only mentions subscribing or upgrading isn't the button
    lambda m: m.replace("<span>Subscribed</span>", "<span>read how to upgrade them first</span>"),
    # something of a post's own in it: a table, a figure, a heading, an image bigger than an icon
    lambda m: m.replace("<p><span>👋 ", "<table><tbody><tr><td>Data first</td></tr></tbody></table><p><span>👋 ", 1),
    lambda m: m.replace("<p><span>👋 ", '<figure><img src="https://news.example.org/a.png" width="300" height="200" alt=""><figcaption>Cap</figcaption></figure><p><span>👋 ', 1),
    lambda m: m.replace("<p><span>👋 ", "<h2>Before we start</h2><p><span>👋 ", 1),
    lambda m: m.replace('width="18" height="18" alt=""><a class="button primary"', 'width="120" height="18" alt=""><a class="button primary"'),
], ids=["no-call-to-subscribe", "too-long", "no-rule", "upgrade-in-words", "table", "figure", "heading", "image"])
def test_an_opening_without_a_pitchs_shape_stays(change):
    post = post_of(html.sanitize(change(RAW), mail=True))
    assert "👋 Hey there, I'm the Example Gardener" in text(post) and FIRST in text(post)
    assert "READ IN APP" not in post  # the frame goes all the same


# --- the hidden preheader, from every mail ---------------------------------------------------------------------------


def test_every_mail_loses_its_title_and_hidden_preheader_and_keeps_a_hidden_layouts_images():
    markup = ('<html><head><title>Weekly notes</title></head><body>'
              '<span style="display:none !important; mso-hide:all; font-size:0">Three things this week &#847;&zwnj;&nbsp;&#847;&zwnj;&nbsp;</span>'
              '<div style="visibility: hidden">Hidden too</div><div style="max-height:0px;overflow:hidden">And this</div>'
              '<div style="max-height:0.5em">Shown: not hidden</div><div style="max-height:0">Still drawn</div>'
              '<div style="display:block;color:#333">Shown</div>'
              '<div style="display:none;max-height:0;overflow:hidden"><a href="https://news.example.org/m"><img src="https://news.example.org/mobile.png" width="300" height="80" alt="For phones"></a></div>'
              '<p style="font-size:0">Read on, <span style="display:none">not this</span>friend.</p></body></html>')
    letter = kind.newsletter(mail("Weekly notes", html=markup), NOW, NOW)
    for gone in ("Weekly notes", "Three things", "͏", "Hidden too", "And this", "not this", "style="):
        assert gone not in letter.html, gone
    assert text(letter.html) == "Shown: not hidden Still drawn Shown Read on, friend."
    assert 'src="https://news.example.org/mobile.png"' in letter.html  # a hidden block with an image is a layout's: kept


def test_reading_a_mail_with_many_hidden_or_nested_blocks_stays_linear():
    nested = '<div style="display:none">x' * 20_000 + "</div>" * 20_000
    deep = ('<div>' * 20_000 + '<a href="https://open.substack.com/pub/x/p/y?utm_campaign=email-read-in-app">READ IN APP</a>'
            + '</div>' * 20_000 + "<div><p>The post.</p></div>")
    wide = ('<div><div><a href="https://open.substack.com/x?utm_campaign=email-read-in-app">READ IN APP</a></div></div>'
            '<div>' + '<div><hr></div>' * 15_000 + '</div>')
    deep_pitch = re.sub(r"<p><span>👋 .*?<div><hr></div>", "<div>" * 20_000 + 'Hi <a href="https://substack.com/redirect/2/x">my podcast</a>'
                        + "</div>" * 20_000 + "<div><hr></div>", RAW, flags=re.S)
    for body in (nested + "<p>Text.</p>", '<span style="display:none">p</span>' * 20_000 + "<p>Text.</p>", deep, wide, deep_pitch):
        started = time.monotonic()
        kind.newsletter(mail("Many", html=body), NOW, NOW)
        # About 0.6 s on a fast machine, nh3 most of it; 2.6 s on GitHub's 2-CPU runner beside another worker. Quadratic
        # work on 20,000 blocks would take minutes: 5 s still tells the two apart.
        assert time.monotonic() - started < 5, body[:40]
