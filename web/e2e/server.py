"""The server loam.ts starts, one per Playwright worker: loam's app, with a clock the specs can move, and a
fake Honcho.

PUT /e2e/clock?at=<ISO instant> makes loam's "today" (loam.http.get_today) and the integrations engine's now (sync
windows, run times) read `at`, and run on from there; PUT /e2e/clock without `at` goes back to the real time. Sessions
and authenticator codes keep the real time, as the browser's cookie jar and totp.ts do. POST /e2e/library {title, html,
…} puts a document in loam's own library, as a way in will, POST /e2e/reader {documents, highlights} the
Reader's documents and highlights under ids of their own, as a detached library holds them, and POST /e2e/book {title, author, highlights} a book,
or with category `podcasts` an episode; DELETE /e2e/library takes the library away again,
which the owner's API refuses. POST /e2e/unplanned {source, key, title, …} adds an entry to your Inbox, as a source
will (loam.unplanned.add: no route of loam's adds one); DELETE /e2e/unplanned empties it. PUT /e2e/briefings/<id>/html
{html} makes a kept briefing one sent with older HTML (before the Reader's look). POST /e2e/ingest/review {job_id,
agent_id, vault_id, path, reason, at?} is a source a curator's run couldn't place, as finish_ingest records one from a
run, reported now or `at` (a day the changelog's Show older reaches). POST /e2e/ingest/take {document_id, agent_id} is a run of that agent taking a queued article, as
ingest_inputs does from a run. POST /e2e/lint/review {job_id, agent_id, vault_id, path, rule, reason} is a vault lint's
problem a run sent you, as finish_lint records one. PUT /e2e/desk/sparks/<id>/check-in {at} moves a Desk spark's
check-in to `at`, as the weeks passing would. PUT /e2e/chat/messages/<id>/proposal {text} gives a panel's reply the
proposal it could have had before #87 (a card from before: the panel proposes nothing now). The routes live here only,
never in loam.app.
Usage: server.py PORT (0: one the OS picks, which uvicorn logs).

Save a web page and feeds read a fake public web, here in this process: names of `.example` resolve to a
public address (93.184.216.34) and an httpx.MockTransport answers for them, so loam's public-address guard holds as in
production (ADR 0013: no test switch allows loopback). POST /e2e/web {host, path, type, body} puts a page or feed there;
DELETE /e2e/web leaves only the defaults (news.example's article, feed and site page).

The Reader's inbox reads the pytest suite's mail host (tests/fake_imap.py), here in this process: an IMAP server
on localhost with UIDPLUS and a CA of its own, trusted by loam here only. GET /e2e/imap says its port, its login and
how many mails INBOX holds; POST /e2e/imap/mail {subject, html} delivers a newsletter there; DELETE /e2e/imap empties it.
The login's password is in E2E_READER_INBOX_PASSWORD; Settings → Setup's "The Reader's inbox" types it in as
e2e-only-not-a-real-reader-password. Settings → Setup's "Your mail" signs in to the same host as sam@example.org
(MAILBOX), with the password e2e-only-not-a-real-password.

Honcho is the pytest suite's fake (tests/fake_honcho.py), in this process: integrations reach it at
http://honcho-api:8000 with the key in E2E_HONCHO_KEY, and everything else over the network as usual. For User & Memory:
POST /e2e/memory/work runs the memory job now (loam.memory.work, under the integration's lock, as the
scheduler's tick every 30 s would), posting your words; POST /e2e/honcho/conclusion {content, level?, times_derived?,
comment_id?} makes a conclusion of your shared view as Honcho's deriver or dream would, citing that comment of yours in
its goal's session once the job posted it; PUT /e2e/honcho/card {facts} sets your peer card (null: none); DELETE
/e2e/honcho/yours drops the shared view's conclusions and the card again. PUT /e2e/memory/dreams {dreams: [{at, outcome,
conclusions?, reason?}]} makes them the nights' dream outcomes kept, as the dream job keeps them ([]: none), so
none is due before the next `dream_at` once one is at or after the last. DELETE /e2e/user-md/suggestions forgets
USER.md's suggestions but the approved ones, which the history names: a dismissed one would refuse its twin from
the next run for 30 days.

ChatGPT's sign-in is the pytest suite's fake too (tests/fake_openai.py): auth.openai.com and chatgpt.com answer from
it, a device code waiting until POST /e2e/openai/entered says it was typed at OpenAI (from then on every code is, at
once), and PUT /e2e/openai/refuse?on=true refusing every start, as OpenAI does for an account without device code
sign-in, until ?on=false.

An Anthropic API key is checked against the pytest suite's fake too (tests/fake_anthropic.py): api.anthropic.com lists
its models for fake_anthropic.KEY, and refuses any other key. So is an OpenRouter key (tests/fake_openrouter.py):
openrouter.ai answers fake_openrouter.KEY's credit ($6.90 left of $10), NO_LIMIT_KEY's without a limit, refuses any
other, and lists its models to anyone.

Snipd's export API is the pytest suite's fake too (tests/fake_snipd.py): api.snipd.com answers from it, and POST
/e2e/snipd/signin runs loam's own pairing against it (loam.integrations.snipd.sign_in), as scripts/snipd-login.sh
would, the fake answering the token at once.

A vault's GitHub is the pytest suite's too (tests/fake_vault.py): https://github.test/owner/personal.git is a bare
repository in a temporary folder, its token in TEST_VAULT_TOKEN, and git as loam runs it the suite's wrapper. The note
editor's spec writes to one of its own, https://github.test/owner/editor.git (TEST_EDITOR_VAULT_TOKEN),
so the vault the other specs read stays as they expect it; so does the checkboxes' spec, to Boxes.git (TEST_BOXES_VAULT_TOKEN), and
the links across vaults' spec, to Home.git and Office.git (TEST_HOME_VAULT_TOKEN, TEST_OFFICE_VAULT_TOKEN), and
the ingest's, to Ingest.git (TEST_INGEST_VAULT_TOKEN), and what the curator's runs made, to Receipt.git
(TEST_RECEIPT_VAULT_TOKEN), whose notes its runs add to and change, and a vault lint's pass, to Lint.git
(TEST_LINT_VAULT_TOKEN), whose notes its runs mend. Chat's @ finder reads Rituals.git (TEST_RITUALS_VAULT_TOKEN), and
a passage's panel Passages.git (TEST_PASSAGES_VAULT_TOKEN), where each test writes the note it asks about.
Settings → Setup's "Your notes" connects https://github.test/owner/notes.git, typing in its token,
e2e-only-not-a-real-vault-token; its host takes e2e-only-read-only-vault-token for reading only, and refuses it a push.

One clock per server, and one server per worker: a pinned test moves its own worker's clock only. The scheduler
follows the pinned clock, too: a sync in a pinned test sets the integration's next_run_at in pinned time, so a spec that
leaves one connected moves its next sync by the pin's shift (a backward pin makes it due at once). A pin a day or more
ahead runs the daily purge and sets its last run to the pinned time, so after unpinning the real purge waits until the
pinned time plus a day."""

import ipaddress
import os
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import Body, HTTPException, Response
from pydantic import AwareDatetime

from loam import db, memory, periods, reading, unplanned
from loam.app import create_app
from loam.http import get_today
from loam.integrations import highlighted, imap_smtp, library, snipd, store
from loam.integrations.html import article_text

sys.path.append(str(Path(__file__).resolve().parents[2] / "tests"))
from fake_honcho import KEY, WORKSPACE, HonchoRemote  # noqa: E402
from fake_vault import VaultRemote  # noqa: E402

os.environ["E2E_HONCHO_KEY"] = KEY
honcho, network = HonchoRemote(), httpx.HTTPTransport()
base = VaultRemote(pytest.MonkeyPatch())  # sets loam.integrations.vault.GIT and TEST_VAULT_TOKEN for this process
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/owner/editor.git", token="github_pat_11EDITOR000000000000_e2e",
            env="TEST_EDITOR_VAULT_TOKEN", alongside=base)
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/owner/boxes.git", token="github_pat_11BOXES0000000000000_e2e",
            env="TEST_BOXES_VAULT_TOKEN", alongside=base)
# Links across vaults' spec: Home (Personal's layout) and Office, a work vault whose note links into Home.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/owner/home.git", token="github_pat_11HOME00000000000000_e2e",
            env="TEST_HOME_VAULT_TOKEN", alongside=base)
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Office.git", token="github_pat_11OFFICE000000000000_e2e",
            env="TEST_OFFICE_VAULT_TOKEN", alongside=base, notes={
                "Meetings/Pricing.md": "---\ntitle: Pricing review\n---\nSee [the decision log](obsidian://open?vault=Home&file=%F0%9F%93%98%20Knowledge"
                                       "%2FMental%20Models%2FDecision%20log) and [a draft](obsidian://open?vault=Home&file=Not%20written%20yet),"
                                       " [never](obsidian://new?vault=Home&file=X&content=gone&overwrite=true).\n"})


# The ingest's spec: a work vault with a daily note, for a job and a source in Needs you.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Ingest.git", token="github_pat_11INGEST00000000000_e2e",
            env="TEST_INGEST_VAULT_TOKEN", alongside=base, notes={"Daily/2026-11-02.md": "# Monday\nA day that reads like work and home at once.\n"})
# What the curator's runs made: a daily note to file, and a concept note for a run to update.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Receipt.git", token="github_pat_11RECEIPT0000000000_e2e",
            env="TEST_RECEIPT_VAULT_TOKEN", alongside=base, notes={
                "Daily/2026-11-02.md": "# Monday\nRead about base rates; the pricing review is next week.\n",
                "Knowledge/Concepts/Base rates.md": "---\ntitle: Base rates\ntype: concept\n---\n# Base rates\nHow often it happens to anyone.\n"})
# A vault lint's pass: a concept note for a run's fix to link to; each test writes the note the run mends.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Lint.git", token="github_pat_11LINT0000000000000_e2e",
            env="TEST_LINT_VAULT_TOKEN", alongside=base, notes={
                "Knowledge/Concepts/Base rates.md": "---\ntitle: Base rates\ntype: concept\n---\n# Base rates\nHow often it happens to anyone.\n"})


# Chat's @ finder: notes to find by the start of their name and add to a message.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Rituals.git", token="github_pat_11RITUALS0000000000_e2e",
            env="TEST_RITUALS_VAULT_TOKEN", alongside=base, notes={
                "Concepts/Team rituals.md": "---\ntitle: Team rituals\n---\n# Team rituals\n\nA ritual is a meeting with a job. The weekly review reads"
                                            " the decision log first, then the open questions.\n\nSee [[Retro formats]].\n",
                "Projects/Retro formats.md": "# Retro formats\n\nStart, stop, continue; or a timeline of the sprint.\n"})


# A passage's panel: two notes to name with @ in a change; each test writes the note whose passage it asks about.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/work-account/Passages.git", token="github_pat_11PASSAGES000000000_e2e",
            env="TEST_PASSAGES_VAULT_TOKEN", alongside=base, notes={
                "Concepts/Weekly review.md": "# Weekly review\n\nEvery Friday the team reads the decision log before reopening a question.\n",
                "Concepts/Architecture decision records.md": "# Architecture decision records\n\nContext, decision, consequences: a decision log"
                                                             " with a fixed form.\n"})
# Settings → Setup's "Your notes": a repository no spec has connected, its token typed in there, and one its host
# takes for reading only (the wrapper's `readonly`), which Setup refuses: loam writes to a vault.
VaultRemote(pytest.MonkeyPatch(), url="https://github.test/owner/notes.git", token="e2e-only-not-a-real-vault-token",
            env="E2E_NOTES_VAULT_TOKEN", alongside=base).read_only("e2e-only-read-only-vault-token")


# Mattermost is the pytest suite's fake too (tests/fake_mattermost.py): https://mattermost.test, its bot's token in
# TEST_MATTERMOST_TOKEN, with a direct message between you and the bot.
from fake_mattermost import ASSISTANT, BOT_TOKEN, OWNER, MattermostRemote  # noqa: E402

os.environ["TEST_MATTERMOST_TOKEN"] = BOT_TOKEN
mattermost = MattermostRemote()
DM = mattermost.direct(OWNER, ASSISTANT)["id"]  # where POST /e2e/mattermost/dm posts, as you (the message view)
from fake_snipd import SnipdRemote  # noqa: E402
from fake_anthropic import Anthropic  # noqa: E402
from fake_openrouter import OpenRouter  # noqa: E402
from fake_openai import Codex  # noqa: E402

snipd_remote = SnipdRemote()
snipd.PACE = 0.05  # the fake answers at once; a second between requests would only slow the spec
openai_remote = Codex()
openai_remote.pending = 10**9  # until a spec says the code was typed at OpenAI
anthropic_remote = Anthropic()
openrouter_remote = OpenRouter()
openrouter_remote.keys["sk-or-v1-FAKE-e2e-only-a-key-without-a-limit"] = {"limit": None, "left": None, "used": 3.1}
# GitHub's API is the pytest suite's fake too (tests/fake_github_api.py): api.github.com, octo-owner's token in
# E2E_GITHUB_TOKEN, a token that doesn't expire.
from fake_github_api import OWNER_TOKEN, FakeGitHub  # noqa: E402

os.environ["E2E_GITHUB_TOKEN"] = OWNER_TOKEN
github_remote = FakeGitHub()
github_remote.expires = None
github_remote.extra[(102, "PUT /contents/docs/e2e.md")] = lambda request: httpx.Response(201, json={"content": {"path": "docs/e2e.md"}})
github_remote.extra[(102, "PUT /pulls/7/merge")] = lambda request: httpx.Response(200, json={"merged": True})
FAKES = {"honcho-api": honcho.transport, "mattermost.test": mattermost.transport, "api.snipd.com": snipd_remote.transport,
         "api.github.com": github_remote.transport, "auth.openai.com": openai_remote.transport, "chatgpt.com": openai_remote.transport,
         "api.anthropic.com": anthropic_remote.transport, "openrouter.ai": openrouter_remote.transport}

# The Reader's inbox: its mail host.
from email.message import EmailMessage  # noqa: E402
from email.utils import format_datetime, make_msgid  # noqa: E402

from email import message_from_bytes, policy  # noqa: E402

from fake_imap import FakeImap, FakeSmtp, client_context  # noqa: E402

READER, READER_PASSWORD = "reader@example.org", "e2e-only-not-a-real-reader-password"
os.environ["E2E_READER_INBOX_PASSWORD"] = READER_PASSWORD
imap_smtp.tls_context = client_context  # the mail host's CA, in this process only
MAILBOX, MAILBOX_PASSWORD = "sam@example.org", "e2e-only-not-a-real-password"  # Settings → Setup's "Your mail"
mailhost = FakeImap({READER: READER_PASSWORD, MAILBOX: MAILBOX_PASSWORD}, uidplus=True).__enter__()
# What loam sends (a password reset link) goes to the pytest suite's SMTP server, as SENDER, whose login is in
# E2E_SENDER_USERNAME and E2E_SENDER_PASSWORD. GET /e2e/smtp says its port and the mails it took.
SENDER, SENDER_PASSWORD = "assistant@example.org", "e2e-only-not-a-real-sender-password"
os.environ["E2E_SENDER_USERNAME"], os.environ["E2E_SENDER_PASSWORD"] = SENDER, SENDER_PASSWORD
smtphost = FakeSmtp({SENDER: SENDER_PASSWORD}).__enter__()


class Transport(httpx.BaseTransport):
    """Honcho's, Mattermost's, Snipd's, GitHub's, OpenAI's, Anthropic's and OpenRouter's hosts to their fakes, any other to the network. Never closed: each sync's client shares it."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return FAKES.get(request.url.host, network).handle_request(request)


# Save a web page and feeds: the public web, faked.
WORDS = "The café on the corner opens on Monday, with coffee and cake for everyone in the street. " * 10


def _item(i: int) -> str:
    when = format_datetime(datetime.now(UTC) - timedelta(hours=i))
    return (f"<item><title>Feed issue {i}</title><link>https://news.example/p/issue-{i}</link><guid>issue-{i}</guid><pubDate>{when}</pubDate>"
            f"<dc:creator>Ana Novak</dc:creator><content:encoded><![CDATA[<p>Feed issue {i}: {WORDS}</p>]]></content:encoded></item>")


def _defaults() -> dict:
    feed = ('<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<channel><title>Café Feed</title><link>https://news.example/</link>{"".join(_item(i) for i in range(3))}</channel></rss>')
    article = (f'<html><head><title>The café opens | Café News</title><meta property="og:site_name" content="Café News"><meta name="author" content="Ana Novak">'
               f'</head><body><nav>Home · About</nav><article><h1>The café opens</h1><p>{WORDS}</p></article><footer>Privacy</footer></body></html>')
    site = '<html><head><title>Café News</title><link rel="alternate" type="application/rss+xml" title="Café Feed" href="/feed.xml"></head><body></body></html>'
    return {("news.example", "/p/cafe"): ("text/html; charset=utf-8", article), ("news.example", "/feed.xml"): ("application/rss+xml", feed),
            ("news.example", "/"): ("text/html", site)}


WEB = _defaults()


def _web(request: httpx.Request) -> httpx.Response:
    found = WEB.get((request.headers.get("host", request.url.host), request.url.path))
    return httpx.Response(200, headers={"Content-Type": found[0]}, content=found[1].encode()) if found else httpx.Response(404)


async def _resolve(host: str, port: int) -> list[str]:
    """As getaddrinfo answers: a literal is itself (so the guard refuses 127.0.0.1), a name of .example the fake web's."""
    try:
        return [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        if host.endswith(".example"):
            return ["93.184.216.34"]
        raise OSError("no such name") from None


app = create_app()
app.state.integrations.web_transport = httpx.MockTransport(_web)
app.state.integrations.web_resolve = _resolve
shift = timedelta()
app.state.integrations.clock = lambda: datetime.now(UTC) + shift
app.state.integrations.transport = Transport()
# No spec asserts it directly: it keeps the server's "today" from disagreeing with the engine's pinned clock.
app.dependency_overrides[get_today] = lambda: periods.today(app.state.settings.timezone, app.state.integrations.clock())


@app.put("/e2e/clock")
def pin(at: AwareDatetime | None = None) -> Response:  # 422 for garbage or a naive time, as the feed's 400
    global shift
    shift = at - datetime.now(UTC) if at else timedelta()
    return Response(status_code=204)


@app.post("/e2e/library")
def library_document(fields: dict = Body()) -> dict:
    if isinstance(fields.get("saved_at"), str):  # JSON has no datetimes: an ISO time
        fields["saved_at"] = datetime.fromisoformat(fields["saved_at"])
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return {"id": reading.add_document(conn, app.state.integrations.clock(), **fields)}


@app.post("/e2e/reader")
def reader_library(fields: dict = Body()) -> dict:
    """Documents and highlights under ids of their own, as a library an instance detached from its Reader holds them
    (Reader's ids and fields, every document with its text): {documents: [{id, title, html, …document fields}],
    highlights: [{id, document_id, content, notes?, created_at?}]}. A highlight's offset is where its passage is."""
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        source = reading.ensure_library(conn)
        texts = {}
        for d in fields["documents"]:
            body = library.text({"id": d["id"], "html_content": d["html"]})
            texts[d["id"]] = reading.passage(article_text(body.data["html"]))
            for item in (library.document(d), body):
                store.store_item(conn, source, library.Library, item, item.remote_key)
        for h in fields["highlights"]:
            item = library.highlight({"parent_id": h["document_id"], "highlight_offset": texts[h["document_id"]].find(h["content"]), **h})
            store.store_item(conn, source, library.Library, item, item.remote_key)
    return {"documents": len(fields["documents"]), "highlights": len(fields["highlights"])}


@app.post("/e2e/book")
def library_book(fields: dict = Body()) -> dict:
    """A book with its highlights, as a way in brings one (loam.integrations.highlighted): {title, author,
    highlights: [{content, location, notes?}], category?} (`podcasts`: an episode), stored in the order given."""
    now = app.state.integrations.clock()
    # Each book's highlights have keys of their own: a second book's are never "seen before" (loam.integrations.highlighted).
    marks = tuple(highlighted.Mark(f"hl:{fields['title']}:{i}", h["content"], notes=h.get("notes", ""), location=h.get("location"),
                                   location_type="location", created_at=f"2026-01-01T00:{i:02d}:00Z") for i, h in enumerate(fields["highlights"]))
    with closing(db.connect(app.state.settings.db_path)) as conn:
        made = highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
            "e2e", f"book:{fields['title']}", fields["title"], marks, author=fields.get("author"), origin="kindle",
            category=fields.get("category", "books")), now, now.date())
    return {"id": made.document}


@app.post("/e2e/snipd/signin")
def snipd_signin() -> dict:
    """loam's pairing with the fake Snipd, as scripts/snipd-login.sh runs it: the Snipd source, signed in and on."""
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return snipd.sign_in(app.state.integrations, conn, say=lambda line: None, sleep=lambda s: None)


@app.post("/e2e/openai/entered")
def openai_entered() -> Response:
    """The code typed at OpenAI: the waiting sign-in's next poll gets the login, and so does every one after it."""
    openai_remote.pending = 0
    return Response(status_code=204)


@app.put("/e2e/openai/refuse")
def openai_refuse(on: bool) -> Response:
    """Every start refused while on, as for an account without device code sign-in."""
    openai_remote.refuse_start = on
    return Response(status_code=204)


@app.delete("/e2e/library")
def library_gone() -> Response:  # the owner's API refuses it: the library holds the only copy of its documents
    with closing(db.connect(app.state.settings.db_path)) as conn:
        if found := conn.execute("SELECT id FROM integration WHERE kind = 'library'").fetchone():
            # Under the run lock, as the owner's delete of an integration: a write that looked its document up there
            # (an open the spec no longer waits for) finishes first, or waits and finds it gone (404).
            with app.state.scheduler.holding(found["id"], place="library"):
                store.delete_integration(conn, found["id"])
        with db.write(conn):
            conn.execute("DELETE FROM reader_newsletter")  # what you made of its newsletters goes with it
    return Response(status_code=204)


@app.put("/e2e/briefings/{briefing_id}/html")
def briefing_html(briefing_id: int, fields: dict = Body()) -> Response:  # a briefing kept with older HTML than loam renders now
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE briefing SET html = ? WHERE id = ?", (fields["html"], briefing_id))
    return Response(status_code=204)


@app.put("/e2e/desk/sparks/{spark_id}/check-in")
def desk_check_in(spark_id: int, fields: dict = Body()) -> Response:  # a spark whose check-in is due: its date moved, as weeks passing would
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE desk_spark SET check_in_at = ? WHERE id = ?", (fields["at"], spark_id))
    return Response(status_code=204)


@app.put("/e2e/chat/messages/{message_id}/proposal")
def chat_proposal(message_id: str, fields: dict = Body()) -> Response:  # an old card: a panel's proposal from before #87
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("UPDATE chat_message SET proposal = ?, proposal_etag = (SELECT a.etag FROM chat_anchor a WHERE a.conversation_id ="
                     " chat_message.conversation_id) WHERE id = ?", (fields["text"], message_id))
    return Response(status_code=204)


@app.post("/e2e/unplanned")
def unplanned_entry(fields: dict = Body()) -> dict:
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return {"id": unplanned.add(conn, **fields)}


@app.post("/e2e/ingest/review")
def ingest_review(fields: dict = Body()) -> dict:
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        return {"id": conn.execute("INSERT INTO ingest (job_id, run_id, agent_id, vault_id, path, sha, outcome, reason, at)"
                                   " VALUES (?, 0, ?, ?, ?, ?, 'review', ?, ?)", (fields["job_id"], fields["agent_id"], fields["vault_id"],
                                                                             fields["path"], "0" * 40, fields["reason"], fields.get("at") or store.now_iso())).lastrowid}


@app.post("/e2e/lint/review")
def lint_review(fields: dict = Body()) -> dict:
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        return {"id": conn.execute("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, outcome, reason, at)"
                                   " VALUES (?, 0, ?, ?, ?, ?, ?, 'review', ?, ?)", (fields["job_id"], fields["agent_id"], fields["vault_id"], fields["path"],
                                                                                "0" * 40, fields["rule"], fields["reason"], store.now_iso())).lastrowid}


@app.post("/e2e/ingest/take")
def ingest_take(fields: dict = Body()) -> dict:
    now = datetime.now(UTC)
    iso = lambda t: t.isoformat(timespec="milliseconds").replace("+00:00", "Z")  # noqa: E731
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        run = conn.execute("INSERT INTO agent_run (agent_id, version, trigger, started_at, expires_at) VALUES (?, 1, 'manual', ?, ?)",
                           (fields["agent_id"], iso(now), iso(now + timedelta(hours=1)))).lastrowid
        conn.execute("UPDATE reader_queue SET run_id = ? WHERE document_id = ?", (run, fields["document_id"]))
    return {"run_id": run}


@app.delete("/e2e/unplanned")
def unplanned_gone() -> Response:
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM unplanned")
    return Response(status_code=204)


@app.post("/e2e/memory/work")
def memory_work() -> Response:
    with closing(db.connect(app.state.settings.db_path)) as conn:
        found = conn.execute("SELECT id FROM integration WHERE kind = 'honcho' AND enabled = 1").fetchone()
    if found is not None:
        with app.state.scheduler.holding(found["id"], place="memory"):
            memory.work(app.state.integrations, found["id"])
    return Response(status_code=204)


@app.post("/e2e/honcho/conclusion")
def honcho_conclusion(fields: dict = Body()) -> dict:
    session, cites = None, None
    if fields.get("comment_id"):
        with closing(db.connect(app.state.settings.db_path)) as conn:
            posted = conn.execute("SELECT session, honcho_id FROM memory_message WHERE comment_id = ? AND honcho_id IS NOT NULL",
                                  (fields["comment_id"],)).fetchone()
        if posted is None:  # a spec's mistake, said plainly: the job hasn't posted that comment (or it never reached an agent)
            raise HTTPException(409, f"comment {fields['comment_id']} isn't posted to Honcho: POST /e2e/memory/work first")
        session, cites = posted["session"], [posted["honcho_id"]]
    if not isinstance(fields.get("content"), str):
        raise HTTPException(422, "content: the conclusion's text")
    return honcho.conclude("owner", fields["content"], level=fields.get("level", "explicit"), times_derived=fields.get("times_derived", 1),
                           session=session, cites=cites)


@app.put("/e2e/honcho/card")
def honcho_card(fields: dict = Body()) -> Response:
    honcho.peers.add((WORKSPACE, "owner"))
    honcho.cards[(WORKSPACE, "owner", "owner")] = fields.get("facts")
    return Response(status_code=204)


@app.delete("/e2e/honcho/yours")
def honcho_yours() -> Response:
    honcho.conclusions = [c for c in honcho.conclusions if c["observer_id"] != "owner"]
    honcho.cards.pop((WORKSPACE, "owner", "owner"), None)
    return Response(status_code=204)


@app.put("/e2e/memory/dreams")
def memory_dreams(fields: dict = Body()) -> Response:
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM memory_dream")
        conn.executemany("INSERT INTO memory_dream (at, outcome, conclusions, reason) VALUES (:at, :outcome, :conclusions, :reason)",
                         [{"conclusions": None, "reason": None} | d for d in fields["dreams"]])
    return Response(status_code=204)


@app.delete("/e2e/user-md/suggestions")
def user_md_suggestions_gone() -> Response:
    with closing(db.connect(app.state.settings.db_path)) as conn, db.write(conn):
        conn.execute("DELETE FROM user_md_suggestion WHERE state != 'approved'")
    return Response(status_code=204)


@app.get("/e2e/imap")
def imap_host() -> dict:
    return {"port": mailhost.port, "user": READER, "mails": len(mailhost.folders["INBOX"].mails)}


app.router.routes.insert(0, app.router.routes.pop())  # before loam.app's fallback, which answers every other GET with the page


@app.get("/e2e/smtp")
def smtp_sent() -> dict:
    mails = [message_from_bytes(raw, policy=policy.default) for _, _, raw in smtphost.received]
    return {"port": smtphost.port, "user": SENDER,
            "mails": [{"to": m["To"], "subject": m["Subject"], "text": m.get_body(("plain",)).get_content()} for m in mails]}


app.router.routes.insert(0, app.router.routes.pop())


@app.post("/e2e/imap/mail")
def imap_mail(fields: dict = Body()) -> Response:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = '"Café News" <news@news.example.org>', READER, fields["subject"]
    msg["Date"], msg["Message-ID"] = format_datetime(datetime.now(UTC)), make_msgid(domain="news.example.org")
    msg.set_content(fields["html"], subtype="html")
    mailhost.append("INBOX", msg.as_bytes())
    return Response(status_code=204)


@app.delete("/e2e/imap")
def imap_empty() -> Response:
    mailhost.reset("INBOX")
    return Response(status_code=204)


@app.post("/e2e/mattermost/dm")
def mattermost_dm(fields: dict = Body()) -> Response:
    mattermost.post(DM, OWNER, fields["text"])
    return Response(status_code=204)


@app.post("/e2e/web")
def web_page(fields: dict = Body()) -> Response:
    WEB[(fields["host"], fields["path"])] = (fields.get("type", "text/html"), fields["body"])
    return Response(status_code=204)


@app.delete("/e2e/web")
def web_reset() -> Response:
    WEB.clear()
    WEB.update(_defaults())
    return Response(status_code=204)


if __name__ == "__main__":
    # Idle connections stay open while the worker lives. The specs' page.request keeps them for the next request
    # (Node's keep-alive agent) and, unlike a browser, doesn't retry one the server closes as it's being reused: with
    # uvicorn's 5 s, a request sent as an idle one timed out failed with "socket hang up".
    uvicorn.run(app, port=int(sys.argv[1]), timeout_keep_alive=86_400)
