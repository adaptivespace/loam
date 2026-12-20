"""The answer budget (loam.mcp.budgeted): every tool, called through /mcp with its largest arguments against a
vault at scale (tests/fake_vault.py) and the rest of loam filled as far as each tool reads, answers at most
mcp.ANSWER_MAX bytes, or mcp.ERROR_MAX for an error, by design and not by the fallback. A tool without an entry in CALLS
fails; a tool over budget today is a strict xfail naming the pull request that fixes it, so that one must remove it.
Then the fallback itself: an answer over mcp.FALLBACK_MAX is a `too_large` error, never a success a runtime would save to a
file, one between the two arrives whole; an error over budget keeps only its code and message, never part of a note.

Text is at its field's limit in characters, or 20,000 (a comment's) where a field has none, mostly ASCII; a field with a
cap in bytes (a goal's notes, a contact's context, a comment) at that cap in emoji, where one item must fit alone; a list
holds more than its tool's largest `limit` answers, or more than enough to be over. The world is built once per module (once
per xdist worker that runs one of these), in about five seconds."""

import json
import random
import re
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from conftest import BASE, TIMEZONE, authenticator, set_up, cleared
from fake_channel import SECRET, FakeChannel
from fake_github_api import OWNER_TOKEN, FakeGitHub, repo
from fake_honcho import WORKSPACE, HonchoRemote
from fake_vault import DAILY, HUB, HUGE, INDEX, LARGE_CONFIG, LOG, SOURCE, VaultRemote, large_notes
from test_gateway import ME, allow, grant
from test_inbound import message, ready
from test_integrations import IcsRemote
from test_mcp import Agent, bearer
from test_memory import connect as integrate
from test_memory import said
from test_notes import connect
from loam import agents, briefing, briefing_config, bundle, chat, comments, contacts, db, desk, github_read, goals, inbound, mcp, memory, notes, passage, periods, reading, secrets, user_md
from loam.app import create_app
from loam.config import Settings
from loam.integrations import core, highlighted, ics, vault
from loam.integrations.honcho import peer

API, UI = "/api/v1", "/ui/api"
WORDS = "A made-up line of text, about decisions and their outcomes, résumés and naïve plans, as people write them. "


def text(n: int) -> str:
    return (WORDS * (n // len(WORDS) + 1))[:n]


def named(prefix: str, n: int) -> str:
    """`prefix`, then text to `n` characters: a name or title as long as its field takes, still its own."""
    return prefix + text(n - len(prefix))


# loam's today, in its timezone, once for the whole file: the runner's own date is another day from Zurich's for an hour or more
# each night, and another month on a 1st. Goals, events and the Desk's sparks all go by it.
DAY = periods.today(TIMEZONE)
TODAY = DAY.isoformat()
TAGS = [f"made-up-{i:02}-" + "x" * 88 for i in range(50)]  # as many tags as a goal or a contact takes, each as long as one may be
WIDE_TAGS = [f"字{i:02}" + "字" * 97 for i in range(50)]  # the same, 3 bytes a character


def emoji(cap: int) -> str:
    """A text at a byte cap, 4 bytes a character: what a cap in characters would let grow to four times its size."""
    return "🧠" * (cap // 4)


NOTES, CONTEXT, COMMENT = emoji(goals.NOTES_BYTES), emoji(contacts.CONTEXT_BYTES), emoji(comments.BODY_BYTES)


def calendar(start: date) -> str:
    """A daily meeting for 500 days, its title and description as long as a field without a limit is here; and DAY_FULL
    meetings of today in loam's timezone, each field as long as a feed keeps it, in a wider script every other one:
    a 1,000-character title and location, a 200-character organizer, and a description as long as loam keeps it, in emoji."""
    about, title = text(20_000).replace(",", "\\,"), named("A made-up daily standup ", 1_000).replace(",", "\\,")
    meetings = "".join(
        f"BEGIN:VEVENT\nUID:full-{i}\nSUMMARY:{ical(wide('A made-up meeting', i, 1_000))}\n"
        f"LOCATION:{ical(wide('A made-up room', i, 1_000))}\n"
        f"DTSTART;TZID={TIMEZONE}:{DAY:%Y%m%d}T{9 + i:02}0000\nDTEND;TZID={TIMEZONE}:{DAY:%Y%m%d}T{9 + i:02}3000\n"
        f'ORGANIZER;CN="{wide("Made-up Organizer", i, 200)}":mailto:organizer{i}.{"x" * 230}@example.org\n'
        f"DESCRIPTION:{'🧠' * ics.DESCRIPTION_MAX}\nEND:VEVENT\n" for i in range(DAY_FULL))
    return (f"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:daily-standup\nSUMMARY:{title}\n"
            f"DTSTART:{start:%Y%m%d}T080000Z\nDTEND:{start:%Y%m%d}T083000Z\nRRULE:FREQ=DAILY;COUNT=500\nDESCRIPTION:{about}\n"
            f"END:VEVENT\n{meetings}END:VCALENDAR\n")


DAY_FULL = 8  # tasks and meetings of today at their most: with or without create_goal's, more than the day's shares hold


def ical(value: str) -> str:
    """A text value as a feed writes it, its commas escaped."""
    return value.replace(",", "\\,")


def wide(prefix: str, i: int, n: int) -> str:
    """`prefix` and `i`, then text to `n` characters: ASCII for an even `i`, 3 bytes a character for an odd one."""
    head = f"{prefix} {i} "
    return head + ("字" * (n - len(head)) if i % 2 else text(n - len(head)))


@dataclass
class World:
    owner: TestClient
    agent: Agent
    vault: int
    ids: dict = field(default_factory=dict)

    def etag(self, path: str) -> str:
        return self.owner.get(f"{UI}/vaults/{self.vault}/notes/{path}").json()["etag"]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-" + "x" * 40)
        mp.setattr(secrets, "_known", set())
        mp.setitem(core.KINDS, "fake", FakeChannel)
        for name, value in (("sent", []), ("fail", None), ("inbox", {}), ("bodies", {}), ("fetched", [])):
            mp.setattr(FakeChannel, name, value)
        mp.setenv("FAKE_TOKEN", SECRET)
        folder = tmp_path_factory.mktemp("budget")
        settings = Settings(db_path=str(folder / "loam.db"), totp_key=Fernet.generate_key().decode(), scheduler=False, env_timezone=TIMEZONE,
                            public_url="https://loam.example.com")
        app = create_app(settings)
        with TestClient(app, base_url=BASE, headers={"Origin": BASE}) as client, closing(db.connect(settings.db_path)) as conn:
            owner = set_up(client, app)
            owner.code = authenticator(app, owner.totp_secret, mp)  # for what asks for a fresh 6-digit code (ADR 0061)
            honcho, ics, hub = HonchoRemote(mp), IcsRemote(mp), github_at_scale()
            ics.text = calendar(DAY - timedelta(days=10))
            app.state.integrations.transport = httpx.MockTransport(  # memory's, the calendar feed's host, and GitHub's
                lambda r: (ics if r.url.host == "outlook.office365.com" else hub if r.url.host == "api.github.com" else honcho).transport.handle_request(r))
            app.state.integrations.web_transport = httpx.MockTransport(lambda r: httpx.Response(200, headers={"Content-Type": "text/html"}, content=WEB_PAGE))
            app.state.integrations.web_resolve = public_resolve  # the Desk's web pages: one, as long as a page may be read
            memory_id = integrate(owner, honcho)
            integrate(owner, ics)
            vault = connect(owner, VaultRemote(mp, notes=large_notes()), **LARGE_CONFIG)
            mp.setenv("GITHUB_OCTO_OWNER_TOKEN", OWNER_TOKEN)
            account, site = github_account(owner, conn)
            # Your contacts at restricted, not their private default (ADR 0066): so the agent, which reads them, acts at restricted
            # and may write to the restricted goals, vault and library its tools measure here.
            lowered = owner.patch(f"{UI}/levels", json={"contacts": "restricted", "code": owner.code()})
            assert lowered.status_code == 200, lowered.text
            made = owner.post(f"{UI}/agents", json=cleared(owner, {"name": "curator", "clearance": "restricted",
                                                                   "scopes": ["read", "write", "calendar", "contacts", "reading"],
                                                                   "vault_grants": [{"vault_id": vault, "level": "write"}],
                                                                   "github_grants": [{"account_id": account, "level": "read"}]}))
            assert made.status_code == 201, made.text
            agent = bearer(app, owner.post(f"{UI}/agents/{made.json()['id']}/tokens").json()["token"])
            agent.id = made.json()["id"]
            w = World(owner, agent, vault, {"memory": memory_id, "repo": site})
            fill(w, app, conn, honcho)
            yield w


# A web page (read_web_page) of about 3 MB, under Save's 5 MB: its title and text as escaped as JSON makes them.
WEB_PAGE = (f"<html><head><title>{'\"' * 3_000}</title></head><body><article><h1>A made-up page</h1>"
            + "".join(f'<p>A "made-up" \\ line {i} 🐦🧠 of the page, {chr(34) * 40} and {chr(92) * 40} as JSON escapes each.</p>' for i in range(20_000))
            + "</article></body></html>").encode()  # 20,000 paragraphs: under the 50,000 tags loam parses (html.too_complex)


async def public_resolve(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


def fill(w: World, app, conn, honcho: HonchoRemote) -> None:
    """Each kind of thing an agent reads, as much of it as a tool answers at most."""
    owner, agent, now = w.owner, w.agent, datetime.now(UTC)
    # Goals: 200 assigned to the agent (its inbox), one with long notes and 200 comments, one of them as long as a comment may be.
    for i in range(200):
        r = owner.post(f"{UI}/goals", json={"title": named(f"A made-up task {i} ", 1_000), "horizon": "week", "date": TODAY,
                                             "notes_md": text(1_000), "assignee_id": agent.id})
        assert r.status_code == 201, r.text
    goal = owner.post(f"{UI}/goals", json={"title": named("A made-up project ", 1_000), "horizon": "month", "date": TODAY,
                                           "notes_md": NOTES, "tags": TAGS}).json()["id"]
    for i in range(300):  # a goal's files: 300, each name as long as one is kept (attachments.NAME_BYTES)
        r = owner.post(f"{UI}/goals/{goal}/attachments", files={"file": (f"{i:03} {text(200)}.pdf", b"%PDF-1.4 made up", "application/pdf")})
        assert r.status_code == 201, r.text
    with db.write(conn):  # one transaction for each kind filled through its module rather than its route: seconds less
        for i in range(200):
            comments.add(conn, goal, COMMENT if i == 0 else text(1_000), agents.OWNER_ID)
    # Contacts: 500, one with the longest context and 100 history entries as long as an entry may be.
    with db.write(conn):
        for i in range(500):
            row, _ = contacts.create(conn, {"name": named(f"Made-up Person {i} ", 200), "email": f"person{i}@example.org",
                                            "phone": "+41 44 000 00 00", "company": text(200), "role": text(200),
                                            "context_md": CONTEXT if i == 0 else text(500), "tags": TAGS}, agents.OWNER_ID)
            w.ids.setdefault("contact", row["id"])
            w.ids.setdefault("person", row["name"])
        for i in range(100):
            entry, _ = contacts.add_entry(conn, w.ids["contact"], date(2026, 1, 1) + timedelta(days=i), text(2_000), agents.OWNER_ID)
        for i in range(300):  # one name, 300 contacts, each detail as long as it may be: contact_moment's 409 ambiguous
            contacts.create(conn, {"name": "Made-up Twin", "email": f"twin{i}.{'x' * 290}@example.org", "company": emoji(800),
                                   "role": emoji(800), "context_md": text(500)}, agents.OWNER_ID)
    w.ids |= {"goal": goal, "entry": entry["id"]}
    # The library: 200 articles and one 300 KB long, 20 newsletters of the last day, and a book with 200 highlights as long as one may be.
    with db.write(conn):
        for i in range(200):
            reading.add_document(conn, now - timedelta(days=2, minutes=i), title=f"A made-up article {i}", html=f"<p>{text(2_000)}</p>",
                                 author="Mara Example", site_name="example.org", summary=text(600))
        w.ids["article"] = reading.add_document(conn, now - timedelta(days=3), title="A made-up long read", html=f"<p>{text(300_000)}</p>")
        for i in range(20):
            reading.add_document(conn, now - timedelta(hours=1, minutes=i), title=f"A made-up letter {i}", html=f"<p>{text(30_000)}</p>",
                                 category="email", site_name="letter.example")
        w.ids["book"] = highlighted.bring(conn, reading.ensure_library(conn), highlighted.Book(
            "test", "book:made-up", "A Made-up Book", tuple(highlighted.Mark(f"hl:{i}", f"{i} {text(8_000)}", location=i, location_type="location")
                                                           for i in range(200)), author="Mara Example", origin="kindle"), now, DAY).document
    # Messages: the agent's own account, 200 conversations, one message as long as loam keeps.
    allow(owner, agents.OWNER_ID, ME)
    # The first with an envelope as large as loam keeps (core.Inbound.item): 100 recipients in to and in cc, each address
    # 320 characters, and 100 attachments with 255-character names, under a 998-character subject: all the sender's.
    widest = {"to": tuple(f"to{n}." + "x" * 300 + "@example.org" for n in range(100)),
              "cc": tuple(f"cc{n}." + "x" * 300 + "@example.org" for n in range(100)),
              "attachments": tuple(core.Attachment(f"{n:03} " + "x" * 251, 1_000) for n in range(100))}
    for i in range(200):
        message(str(i), f"sender{i}@example.org", named(f"A made-up subject {i} ", 998) if i == 0 else f"A made-up subject {i}", text(2_000),
                conversation=f"<c{i}@x>", **(widest if i == 0 else {}))
    FakeChannel.bodies["0"] = text(200_000)
    agent.account = ready(app, owner, "curator@", "agent", agent_id=agent.id)
    assert grant(owner, agent, {"account_id": agent.account, "level": "send"}).status_code == 200
    w.ids["message"] = agent.get(f"{API}/messages", params={"limit": 1}).json()["messages"][0]["id"]
    # Memory: 50 memories as long as one may be. The first through loam, which makes the agent's peer; the rest straight
    # into the fake, whose duplicate check compares every pair of texts (seconds each at this length).
    assert agent.post(f"{API}/memory", json={"text": text(4_000)}).status_code == 201
    for i in range(49):
        words = WORDS.split()
        random.Random(i).shuffle(words)
        honcho.conclude(peer(agent.id), (f"Memory {i}: " + (" ".join(words) + " ") * 40)[:4_000])
    # Your words, as many as search_episodes finds, each as long as one message of them; the agent reads private data, so
    # it finds them. Comments of yours on a goal it reads, as memory keeps them.
    for i in range(memory.SEARCH_MAX):
        row, _ = comments.add(conn, goal, named(f"Words {i}: ", memory.WORDS_MAX), agents.OWNER_ID)
        said(app, w.ids["memory"], conn, row["body_md"], source="comment", goal_id=goal, comment_id=row["id"])
    # memory's card of you, full: as many facts as it holds, each as long as a suggestion may quote one.
    honcho.cards[(WORKSPACE, "owner", "owner")] = [named(f"Fact {i}: ", user_md.FACT_MAX) for i in range(user_md.FACTS_MAX)]
    # USER.md near its limit, with room for the suggestions' and the calls' entries; 10 suggestions dismissed in the last
    # 30 days and 9 waiting, each resting on every fact, so suggest_user_profile's makes WAITING_MAX.
    limit = owner.get(f"{UI}/user-md").json()["limit"]
    body = "\n\n".join(named(f"Made-up entry {i}: ", 80) for i in range(limit // 82))[:limit - 200]
    assert owner.put(f"{UI}/user-md", json={"body": body, "etag": user_md.etag("")}).status_code == 200
    for i in range(10 + user_md.WAITING_MAX - 1):
        r = agent.post(f"{API}/user-md/suggestions", json={"operations": [{"action": "add", "text": f"Suggested fact {i}."}],
                                                         "reason": text(user_md.REASON_MAX), "facts": honcho.cards[(WORKSPACE, "owner", "owner")]})
        assert r.status_code == 201, r.text
        if i < 10:
            assert owner.post(f"{UI}/user-md/suggestions/{r.json()['id']}/dismiss").status_code == 200
    # DAY_FULL tasks of your own today, in loam's timezone, each field at its most, in a wider script every other one:
    # briefing_inputs' tasks, more than its share holds, whether create_goal's has run on this worker or not.
    for i in range(DAY_FULL):
        r = owner.post(f"{UI}/goals", json={"title": wide("A made-up task of today", i, 1_000), "horizon": "day", "date": TODAY,
                                             "notes_md": NOTES, "tags": WIDE_TAGS if i % 2 else TAGS})
        assert r.status_code == 201, r.text
    # The briefing's default, every source read by a section: 20 of the book's highlights shortlisted, each as long
    # as one may be; every horizon, the vault's note updates (its notes all changed today), and the Desk's pages,
    # BRIEFING_PAGES of them published in the last minute, their sparks' names and headlines as long as they may be. Each
    # source once, however many sections read it; as many sections as a template may have, each reading every source;
    # and the guidance, headings and prompts as long as they may be.
    config = owner.get(f"{UI}/briefing/config").json()["config"]
    assert {n for s in config["sections"] for n in s["lists"] + [m.lower() for m in re.findall(r"@(\w+)", s["prompt"])]} >= set(config["sources"])
    every = " ".join(f"@{n}" for n in config["sources"])
    config["sections"][-1:-1] = [{"key": f"more_{n}", "kind": "prose", "heading": f"More {n}", "prompt": every}
                                 for n in range(briefing_config.SECTIONS_MAX - len(config["sections"]))]
    used = sum(briefing.answer_size(s["heading"]) + briefing.answer_size(s["prompt"]) for s in config["sections"])
    config["guidance"] = "🧠" * ((briefing_config.WORDS_BYTES - used - 2) // 4)  # the template's words at their most
    config["sources"]["tasks"]["horizons"] = ["day", "week", "month", "quarter", "year"]
    config["sources"]["notes"] = {"on": True, "vaults": [w.vault]}
    config["sources"]["desk"] = {"on": True}
    assert owner.put(f"{UI}/briefing/config", json=config | {"task": {"agent_id": agent.id}}).status_code == 200  # it writes the briefing
    # Try it: one of those sections, reading every source, tried by the agent. Its answer is briefing_inputs' for
    # yesterday, through the same page (briefing.page), so what fills that one at its fullest fills this one at most as full.
    r = owner.post(f"{UI}/briefing/trial", json=config | {"key": "more_0"})
    assert r.status_code == 202, r.text
    w.ids["trial"] = r.json()["id"]
    with db.write(conn):  # paused: no editor's work today, but their pages are published
        for i in range(BRIEFING_PAGES):
            spark = conn.execute("INSERT INTO desk_spark (code, name, brief_json, status, created_at) VALUES (?, ?, '{}', 'paused', ?)",
                                 (f"Z{i // 26 % 26 + 65:c}{i % 26 + 65:c}".replace("Z", "Q", 1), "🐦" * 60, "2026-01-01T00:00:00.000Z")).lastrowid
            edition = conn.execute("INSERT INTO desk_edition (spark_id, date, is_first, quiet, items_read, left_out, agent_id, created_at)"
                                   " VALUES (?, '2026-01-01', 1, 0, 2, 0, ?, ?)", (spark, agent.id, store_now(now - timedelta(minutes=1)))).lastrowid
            for slot in ("lead", "second"):
                conn.execute("INSERT INTO desk_story (edition_id, slot, position, document_id, headline, title) VALUES (?, ?, 0, ?, ?, ?)",
                             (edition, slot, "0" * 26, "🧠" * 500, "🧠" * 500))
    # The ingest and lint jobs over the vault: one over the large sources, and one each over the source that names 300
    # notes and over the 60 KB daily note alone, which other calls here may rewrite, and so reorder.
    for name, patterns in (("daily", ["Inputs/**", "Daily/**", "Archive/**"]), ("inputs", ["Inputs/**"]), ("long", ["Daily/**"])):
        r = owner.post(f"{UI}/ingest/jobs", json={"name": name, "agent_id": agent.id, "cap": 50, "sources": [
            {"vault_id": w.vault, "patterns": patterns, "target_vault_id": w.vault}]})
        assert r.status_code == 201, r.text
        w.ids.setdefault("ingest", r.json()["id"])
    r = owner.post(f"{UI}/lint/jobs", json={"vault_id": w.vault, "agent_id": agent.id, "cap": 100})
    assert r.status_code == 201, r.text
    w.ids["lint"] = r.json()["id"]
    w.ids["event"] = owner.get(f"{UI}/events", params={"from": TODAY, "to": (DAY + timedelta(days=1)).isoformat()}
                               ).json()["events"][0]["id"]
    desk_page(w, conn)
    desk_sparks(w, conn)
    # A newsletter of the last hour in a script of 3 bytes a character: the briefing's alone (no Desk spark finds it). Its
    # title and summary as long as the library keeps them, its author and site name, which it keeps whole, longer than the
    # briefing passes on, and its link as long as the briefing passes one on.
    link = "https://letter.example/"
    with db.write(conn):
        reading.add_document(conn, datetime.now(UTC) - timedelta(minutes=30), title="長い手紙" * 125, html=f"<p>{'字' * 30_000}</p>",
                             category="email", site_name="字" * 1_000, author="字" * 1_000, summary="字" * 2_000,
                             url=link + "x" * (briefing.URL_BYTES - len(link) - 2))  # its 2 quotes


GITHUB_TEXT = ('"\\' + "🧠") * 21_845 + "x"  # 65,536 characters, GitHub's most for a body or a comment, as escaped as JSON makes them
GITHUB_LONG = "🧠" * 1_000  # a name or a path GitHub keeps longer than loam passes on
SHA = "c" * 40


def github_at_scale() -> FakeGitHub:
    """A GitHub account with 300 more repositories, named as long as GitHub allows, and on its public one a pull
    request (#7) and an issue (#8) at GitHub's most: title, body, 100 labels and reviewers, a 2 MB diff, 250 comments,
    files, reviews and line comments (three of GitHub's pages), each text as long as GitHub keeps one, 100 statuses and
    Actions runs, and 300 issues for the search."""
    hub = FakeGitHub()
    hub.repos["octo-owner"] += [repo(1_000 + n, f"octo-owner/{n:03}" + "r" * 97, "public") for n in range(300)]
    title, labels = "🧠" * 256, [{"name": "🧠" * 50} for _ in range(100)]
    people = [{"login": f"{n:03}" + "o" * 36} for n in range(100)]
    hub.add_pull(102, 7, title=title, body=GITHUB_TEXT, sha=SHA, diff=("+" + '"\\🧠' * 30 + "\n") * 20_000)
    hub.add_issue(102, 8, title=title, body=GITHUB_TEXT, labels=labels, assignees=people)
    hub.items[(102, 7)]["labels"] = hub.pulls[(102, 7)]["labels"] = labels
    hub.pulls[(102, 7)] |= {"requested_reviewers": people, "base": {"ref": GITHUB_LONG, "sha": "b" * 40, "label": GITHUB_LONG},
                            "head": {"ref": GITHUB_LONG, "sha": SHA, "label": GITHUB_LONG}}
    for n in range(300):
        hub.add_issue(102, 100 + n, title=title, body=GITHUB_TEXT, labels=labels)
    url = "https://github.com/octo-owner/site/pull/7#"
    hub.lists[(102, 7, "comments")] = [{"id": n, "user": {"login": "o" * 39}, "body": GITHUB_TEXT, "html_url": url + GITHUB_LONG} for n in range(250)]
    hub.lists[(102, 7, "files")] = [{"filename": GITHUB_LONG, "previous_filename": GITHUB_LONG, "status": "renamed", "patch": GITHUB_TEXT}
                                     for _ in range(250)]
    hub.lists[(102, 7, "reviews")] = [{"id": n, "user": {"login": "o" * 39}, "state": "COMMENTED", "body": GITHUB_TEXT, "html_url": url + GITHUB_LONG}
                                       for n in range(250)]
    hub.lists[(102, 7, "review_comments")] = [{"id": n, "in_reply_to_id": 1, "user": {"login": "o" * 39}, "path": GITHUB_LONG, "line": 1,
                                               "diff_hunk": GITHUB_TEXT, "body": GITHUB_TEXT, "html_url": url + GITHUB_LONG} for n in range(250)]
    hub.statuses[SHA] = [{"context": GITHUB_LONG, "state": "failure", "description": GITHUB_LONG, "target_url": "https://ci.example/" + GITHUB_LONG}
                         for _ in range(100)]
    hub.runs[SHA] = [{"name": GITHUB_LONG, "status": "completed", "conclusion": "failure", "event": GITHUB_LONG, "html_url": url + GITHUB_LONG}
                     for _ in range(100)]
    file = ('"\\🧠' * (github_read.RAW_MAX // 6)).encode()  # a file at the most loam reads raw, as escaped as JSON makes it
    hub.extra[(102, "/contents/big.txt")] = lambda request: httpx.Response(200, content=file)
    return hub


def github_account(owner: TestClient, conn) -> tuple[int, int]:
    """The account, switched on with every repository it sees: (its id, the public repository's source id)."""
    r = owner.post(f"{UI}/integrations", json={"kind": "github", "name": "Personal on GitHub", "default_tags": ["personal"], "config": {"login": "octo-owner"},
                                               "secret_refs": {"token": "GITHUB_OCTO_OWNER_TOKEN"}, "code": owner.code()})
    assert r.status_code == 201, r.text
    account = r.json()["id"]
    assert owner.post(f"{UI}/integrations/{account}/discover").status_code == 200
    assert owner.patch(f"{UI}/integrations/{account}", json={"enabled": True}).status_code == 200
    with db.write(conn):
        conn.execute("UPDATE integration_source SET visible = 1 WHERE integration_id = ?", (account,))
    return account, conn.execute("SELECT id FROM integration_source WHERE integration_id = ? AND remote_id = '102'", (account,)).fetchone()[0]


DESK_SPARKS = 25  # as many sparks as anyone keeps, and more: the index pages them, one spark's answer is its own
BRIEFING_PAGES = 12  # more Desk pages since the last briefing than the briefing passes on


def store_now(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def desk_sparks(w: World, conn) -> None:
    """The Desk: sparks due today, each as full as it can be: a brief of 17 lines of 600 bytes, weekly on today's day, 5 web queries of 400, its own Desk
    conversation of 20 messages as long as a chat message may be, 12 verdicts and 12 wanted events written as long as
    add_event keeps them, and an archive of 12 documents with titles as long as the library's, shown yesterday; its
    candidates the day's 20 newsletters of 30,000 characters."""
    assert w.owner.put(f"{UI}/desk/settings", json={"editor_id": w.agent.id}).status_code == 200  # the agent is the Desk editor
    line = "🐦" * 150  # 150 characters, 600 bytes: a brief line's most
    path = "🐦" * 99 + ".md"  # 399 bytes: a note path's most
    brief = {"follows": line, "more_like": [line] * 8, "leave_out": [line] * 8, "cadence": "weekly", "weekday": desk.WEEKDAYS[DAY.weekday()],
             "starts_from": {"vault_id": w.vault, "path": path}}
    refused = w.owner.post(f"{UI}/desk/sparks", json={"name": "Control", "brief": brief | {"follows": "\x01" * 300}})
    assert refused.status_code == 422, refused.text  # a control character is six bytes as JSON: never in a brief
    with db.write(conn):  # the newest in the window: its title, text and sender as long as a candidate's may be
        reading.add_document(conn, datetime.now(UTC) - timedelta(minutes=1), title="🧠" * 500, html=f"<p>{'🧠' * 30_000}</p>",  # an article: the briefing's newsletters are its own
                             site_name="🧠" * 300, author="🧠" * 300, sender="s" * 150 + "@" + "🧠" * 150)
    yesterday = (DAY - timedelta(days=1)).isoformat()
    for i in range(DESK_SPARKS):
        r = w.owner.post(f"{UI}/desk/sparks", json={"name": "🐦" * 59 + f"{i % 10}", "brief": brief,
                                                   "sources": {"queries": ["made-up letter"], "senders": ["s" * 150 + "@" + "🧠" * 150],
                                                               "web": {"queries": ['"' * 133 + "🐦" * 66] * desk.WEB_QUERIES_MAX}}})  # 397 bytes each, as escaped as can be
        assert r.status_code == 201, r.text
        spark = r.json()["id"]
        w.ids.setdefault("spark", spark)
        with db.write(conn):
            conn.execute("UPDATE desk_spark SET created_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (spark,))
            conn.execute("INSERT INTO conversation (id, agent_id, title, created_at, updated_at, desk_spark_id) VALUES (?, ?, 't', 'x', 'x', ?)",
                         (f"desk-{i}", w.agent.id, spark))
            for m in range(20):
                conn.execute("INSERT INTO chat_message (id, conversation_id, author_id, text, created_at) VALUES (?, ?, 0, ?, ?)",
                             (f"desk-{i}-{m:02}", f"desk-{i}", "🧠" * 20_000, f"2026-01-01T00:00:{m:02}Z"))
            title = "🧠" * (desk.CHECK_IN_TITLE // 4)  # at its most: as answer_check_in keeps each title
            desk.add_event(conn, spark, "check_in", {"worth": [{"document_id": "0" * 26, "title": title}] * 6,
                                                    "drop": [{"document_id": "1" * 26, "title": title}] * 6, "text": "🧠" * 2_000})
            for e in range(12):
                desk.add_event(conn, spark, "verdict", {"verdict": "yes", "label": "borderline"}, "0" * 26)
                desk.add_event(conn, spark, "wanted", {"title": "🧠" * 500, "reason": "🧠" * 40, "edition_date": yesterday}, "0" * 26)
            edition = conn.execute("INSERT INTO desk_edition (spark_id, date, is_first, quiet, items_read, left_out, agent_id, created_at)"
                                   " VALUES (?, ?, 1, 0, 12, 0, ?, 'x')", (spark, yesterday, w.agent.id)).lastrowid
            for k in range(12):
                conn.execute("INSERT INTO desk_story (edition_id, slot, position, document_id, headline, title) VALUES (?, 'rail', ?, ?, ?, ?)",
                             (edition, k, f"{k:026}", "🧠" * 500, "🧠" * 500))


PASSAGE = "The robin sings through the winter in the gardens of the town."


def desk_page(w: World, conn) -> None:
    """The Desk: a spark, and 43 documents titled as long as the library keeps titles, for a page as full as one
    can be (publish_edition's own answer is a few words, whatever the page)."""
    r = w.owner.post(f"{UI}/desk/sparks", json={"name": "A made-up spark", "brief": {"follows": "A made-up subject"}})
    assert r.status_code == 201, r.text
    w.ids["page_spark"] = r.json()["id"]
    with db.write(conn):
        conn.execute("UPDATE desk_spark SET created_at = '2026-01-01T00:00:00.000Z' WHERE id = ?", (w.ids["page_spark"],))
        w.ids["page_docs"] = [reading.add_document(conn, datetime.now(UTC) - timedelta(days=5), title="🧠" * 500, html=f"<p>{PASSAGE}</p>",
                                                   site_name="🧠" * 300) for _ in range(43)]


def full_page(w: World) -> dict:
    docs, story = w.ids["page_docs"], lambda d: {"document_id": d, "headline": "🧠" * 120, "excerpt": PASSAGE, "why": "🧠" * 240,
                                                 "new_to_notes": "🧠" * 400}
    return {"spark_id": w.ids["page_spark"], "read": 43, "lead": story(docs[0]), "second": story(docs[1]),
            "rail": [{"kind": "also-today", "document_id": d, "headline": "🧠" * 120} for d in docs[2:7]],
            "undercurrents": [{"label": "🧠" * 40, "document_id": d, "excerpt": PASSAGE} for d in docs[7:13]],
            "left_out": [{"document_id": d, "reason": "🧠" * 40} for d in docs[13:43]]}


@dataclass(frozen=True)
class Call:
    """One call of `tool`: its arguments (or a function of the world that gives them), whether it's refused (`error`),
    and, while it's over budget, the pull request that fixes it (`over`: a strict xfail). `caller`: who calls it, when
    it isn't the world's agent (a tool only a certain run is offered: propose_change)."""
    tool: str
    args: dict | Callable[[World], dict] = field(default_factory=dict)
    error: bool = False
    over: str = ""
    name: str = ""
    caller: Callable[[World], Agent] | None = None


def anchored_run(w: World) -> Agent:
    """A change in place's run (#87) for a passage of the vault's daily note, its bundle fetched: the one caller
    propose_change is listed to. Made once, when a call first needs it, so it doesn't expire while the module's other calls run."""
    if "proposer" not in w.ids:
        app = w.owner.app
        made = w.owner.post(f"{UI}/agents", json={"name": "proposer", "scopes": ["write"], "vault_grants": [{"vault_id": w.vault, "level": "read"}]})
        assert made.status_code == 201, made.text
        note = w.owner.get(f"{UI}/vaults/{w.vault}/notes/{DAILY}").json()
        u16 = lambda s: len(s.encode("utf-16-le")) // 2  # noqa: E731  (the page's offsets: UTF-16 code units)
        body = note["body"]
        anchor = {"vault_id": w.vault, "path": DAILY, "from": u16(body[:200]), "to": u16(body[:300]), "passage": body[200:300], "etag": note["etag"]}
        assert w.owner.put(f"{UI}/agents/chief-of-staff", json={"agent_id": made.json()["id"]}).status_code == 200
        asked = w.owner.post(f"{UI}/chat/changes", json={"text": "Expand on this", "anchor": anchor})
        assert asked.status_code == 201, asked.text
        orchestrator = bearer(app, w.owner.post(f"{UI}/orchestrator/tokens").json()["token"])
        run = orchestrator.post(f"{API}/agents/{made.json()['id']}/runs").json()
        token = run["run_token"]
        assert bearer(app, token).get(f"{API}/runs/{run['run_id']}/bundle").status_code == 200
        w.ids["proposer"] = token
    return bearer(w.owner.app, w.ids["proposer"])


def replying_run(w: World) -> Agent:
    """A plain chat's run, its bundle fetched: the one caller attach_file is listed to (#127). Made once, as anchored_run."""
    if "replier" not in w.ids:
        app = w.owner.app
        made = w.owner.post(f"{UI}/agents", json={"name": "replier", "scopes": ["write"]})
        assert made.status_code == 201, made.text
        asked = w.owner.post(f"{UI}/chat/conversations", json={"agent_id": made.json()["id"], "text": "A CSV, please"})
        assert asked.status_code == 201, asked.text
        orchestrator = bearer(app, w.owner.post(f"{UI}/orchestrator/tokens").json()["token"])
        run = orchestrator.post(f"{API}/agents/{made.json()['id']}/runs").json()
        assert bearer(app, run["run_token"]).get(f"{API}/runs/{run['run_id']}/bundle").status_code == 200
        w.ids["replier"] = run["run_token"]
    return bearer(w.owner.app, w.ids["replier"])


NEW = "📘 Knowledge/Concepts/🧩 A made-up long note.md"  # write_note's: a new note where the vault lints
CALLS = [
    Call("me"),
    Call("search", {"q": "made", "limit": 20}),
    Call("remember", {"text": text(4_000)}),
    Call("recall", {"query": "made-up decisions", "limit": 50}),
    Call("ask_memory", {"question": text(500)}),
    Call("search_episodes", {"q": "made", "limit": 20}),
    Call("keep_episode", {"text": text(600)}, error=True),  # a run's token only, as finish_ingest and finish_lint: their refusal
    # Only a change in place's run is offered it: the longest proposal, then one over its limit.
    Call("propose_change", {"text": "🧠" * chat.PASSAGE_MAX}, caller=anchored_run),
    Call("propose_change", {"text": "🧠" * (chat.PASSAGE_MAX + 1)}, error=True, name="over", caller=anchored_run),
    # Only a plain chat's run is offered it: a large text file, whose answer is the file's few fields.
    Call("attach_file", {"name": "🧠 week.csv", "text": "🧠" * 100_000, "media_type": "text/csv"}, caller=replying_run),
    Call("user_profile", lambda w: {"operations": [{"action": "add", "text": "Prefers made-up examples in every test."}],
                                    "etag": w.owner.get(f"{UI}/user-md").json()["etag"]}),
    Call("user_profile", {"operations": [{"action": "add", "text": "Prefers made-up examples."}], "etag": "0" * 40}, error=True, name="stale"),
    Call("owner_card"),
    Call("suggest_user_profile", lambda w: {"operations": [{"action": "add", "text": "Writes made-up notes."}], "reason": text(300),
                                            "facts": [named(f"Fact {i}: ", 500) for i in range(40)]}),
    Call("user_profile_suggestions"),
    Call("list_inbox", {"limit": 200}),
    Call("inbox_done", lambda w: {"item_id": w.agent.get(f"{API}/inbox", params={"limit": 1}).json()["items"][0]["id"]}),
    Call("list_goals", {"open": True, "include": "subtree", "limit": 200}),
    Call("get_goal", lambda w: {"goal_id": w.ids["goal"]}),
    Call("create_goal", {"title": text(1_000), "horizon": "day", "date": TODAY, "notes_md": NOTES, "tags": TAGS}),
    Call("update_goal", lambda w: {"goal_id": w.ids["goal"], "title": text(1_000), "notes_md": NOTES, "tags": TAGS}),
    Call("list_comments", lambda w: {"goal_id": w.ids["goal"]}),
    Call("add_comment", lambda w: {"goal_id": w.ids["goal"], "body_md": COMMENT}),
    Call("list_attachments", lambda w: {"goal_id": w.ids["goal"]}),
    Call("get_event", lambda w: {"event_id": w.ids["event"]}),
    Call("list_events", {"from": TODAY, "to": (DAY + timedelta(days=500)).isoformat()}),
    Call("create_event", {"title": text(500), "start": f"{TODAY}T09:00:00+01:00", "description": text(5_000)}, error=True),  # no time-block calendar
    Call("update_event", lambda w: {"event_id": w.ids["event"], "description": text(5_000)}, error=True),  # a feed's: not loam's to change
    Call("list_contacts", {"limit": 500}),
    Call("get_contact", lambda w: {"contact_id": w.ids["contact"]}),
    Call("list_contact_history", lambda w: {"contact_id": w.ids["contact"], "limit": 500}),
    Call("create_contact", {"name": named("Made-up Newcomer ", 200), "email": "newcomer@example.org", "phone": "+41 44 000 00 01", "company": text(200),
                            "role": text(200), "context_md": CONTEXT, "tags": TAGS}),
    Call("update_contact", lambda w: {"contact_id": w.ids["contact"], "company": text(200), "role": text(200), "context_md": CONTEXT, "tags": TAGS}),
    Call("update_contact", lambda w: {"contact_id": w.ids["contact"], "name": named("Made-up Renamed ", 200),  # an overwrite: held
                                      "context_md": "🎯" * (contacts.CONTEXT_BYTES // 4)}, name="held"),
    Call("add_contact_entry", lambda w: {"contact_id": w.ids["contact"], "text": text(2_000)}),
    Call("suggest_contact_merge", lambda w: {"contact_id": w.ids["contact"], "reason": text(300),  # 202: your owner decides
                                            "other_id": w.agent.post(f"{API}/contacts", json={"name": "Made-up Other"}).json()["id"]}),
    Call("update_contact_entry", lambda w: {"entry_id": w.ids["entry"], "text": text(2_000)}, error=True),  # your owner's: not the agent's
    Call("contact_moment", lambda w: {"name": w.ids["person"], "email": "person0@example.org", "company": text(200), "text": text(2_000), "tag": "personal",
                                      "source": {"kind": "note", "vault_id": w.vault, "path": HUB, "sha": w.etag(HUB)}}),
    Call("contact_moment", lambda w: {"name": "Made-up Twin", "text": text(2_000), "tag": "work",  # 300 contacts by that name: your owner decides
                                      "source": {"kind": "note", "vault_id": w.vault, "path": HUB, "sha": w.etag(HUB)}}, name="asked"),
    Call("contact_moment", lambda w: {"name": "Made-up Twin", "text": text(2_000), "tag": "work", "ask_owner": False,  # the agent picks: the 409
                                      "source": {"kind": "note", "vault_id": w.vault, "path": HUB, "sha": w.etag(HUB)}}, error=True, name="ambiguous"),
    Call("list_documents", {"limit": 200}),
    Call("get_document", lambda w: {"document_id": w.ids["article"], "format": "text", "max_chars": 100_000}),
    Call("get_document", lambda w: {"document_id": w.ids["book"], "format": "html"}, name="book"),  # its 200 highlights: list_highlights'
    Call("list_highlights", lambda w: {"document_id": w.ids["book"], "limit": 200}),
    Call("list_vaults"),
    Call("list_notes", lambda w: {"vault_id": w.vault, "limit": 100}),
    Call("get_note", lambda w: {"vault_id": w.vault, "path": HUB}, name="hub"),
    Call("get_note", lambda w: {"vault_id": w.vault, "path": INDEX}, name="index"),
    Call("get_note", lambda w: {"vault_id": w.vault, "path": LOG}, name="log"),
    Call("get_note", lambda w: {"vault_id": w.vault, "path": DAILY}, name="daily"),
    Call("get_note", lambda w: {"vault_id": w.vault, "path": HUGE}, name="huge"),  # over NOTE_MAX: never read
    Call("write_note", lambda w: {"vault_id": w.vault, "path": NEW, "body": "---\ntitle: A made-up long note\ntype: concept\n---\n" + text(60_000)},
         name="lint"),  # a receipt with lint's problems
    Call("write_note", lambda w: {"vault_id": w.vault, "path": DAILY, "body": text(60_000), "etag": w.etag(DAILY)}, error=True, name="paged"),
    Call("write_note", lambda w: {"vault_id": w.vault, "path": INDEX, "body": "# Index\n", "etag": "0" * 40}, error=True, name="stale"),
    Call("append_note", lambda w: {"vault_id": w.vault, "path": LOG, "append": text(2_000)}),
    Call("edit_note", lambda w: {"vault_id": w.vault, "path": DAILY, "etag": w.etag(DAILY), "edits": daily_edits(w)}),  # 60 KB, as many edits as it takes
    Call("edit_note", lambda w: {"vault_id": w.vault, "path": DAILY, "etag": w.etag(DAILY), "edits": [  # 100 that aren't there, 2,000,000 characters
        {"old": "🧠" * 19_995 + f"{i:05}", "new": ""} for i in range(100)]}, error=True, name="missing"),
    Call("edit_note", lambda w: {"vault_id": w.vault, "path": DAILY, "etag": w.etag(DAILY), "edits": [{"old": "🧠" * notes.BODY_MAX, "new": "x"}]},
         error=True, name="over"),  # over the field's limit
    Call("edit_note", lambda w: {"vault_id": w.vault, "path": INDEX, "etag": "0" * 40, "edits": [{"old": "# Index", "new": "# Notes"}]},
         error=True, name="stale"),
    Call("list_vault_changes", lambda w: {"vault_id": w.vault, "limit": 200}),
    Call("lint_note", lambda w: {"vault_id": w.vault, "path": INDEX, "body": large_notes()[INDEX]}),
    Call("ingest_inputs", {"job": "daily"}),
    Call("ingest_inputs", {"job": "inputs"}, name="candidates"),  # a source naming 300 notes: its first 50
    Call("ingest_inputs", {"job": "long"}, name="paged"),  # a 60 KB note: alone, in pages
    Call("finish_ingest", lambda w: {"job_id": w.ids["ingest"], "sources": [{"vault_id": w.vault, "path": HUB, "sha": w.etag(HUB), "outcome": "skipped"}]},
         error=True),
    # Organise my notes (#94) is a base kept in loam's, never this git vault's: refused; its pages are measured in
    # tests/test_notes_organise.py.
    Call("organise_inputs", lambda w: {"vault_id": w.vault}, error=True),
    Call("propose_places", lambda w: {"vault_id": w.vault, "places": [{"path": HUB, "sha": "0" * 40, "folder": "Notes", "summary": text(300)}]}, error=True),
    Call("lint_inputs", lambda w: {"vault_id": w.vault}),
    Call("finish_lint", lambda w: {"job_id": w.ids["lint"], "problems": [{"path": HUB, "sha": "0" * 40, "rule": "orphan", "outcome": "skipped"}]},
         error=True),
    Call("send", lambda w: {"account_id": w.agent.account, "to": [ME], "subject": text(200), "body": text(20_000)}),
    Call("briefing_inputs", {"limit": 20}),  # its first page: the CJK newsletter at its most, beside the day at its fullest
    Call("send_briefing", {"sections": {}, "themes": []}, error=True),  # its sections are checked first
    Call("briefing_trial", lambda w: {"trial_id": w.ids["trial"]}),  # briefing_inputs' answer for yesterday, one section reading every source
    Call("answer_trial", lambda w: {"trial_id": w.ids["trial"], "sections": {}}, error=True),  # that section, required, missing: checked as a send's
    Call("publish_edition", {"spark_id": 999_999, "read": 0}, error=True),  # no such spark: a 422 that names it
    Call("desk_inputs", {"mode": "dry_run", "query": ["made-up"]}),  # every document of the last two weeks with the word, paged
    Call("desk_inputs", {}, name="index"),  # DESK_SPARKS due sparks: the index, paged
    Call("desk_inputs", lambda w: {"spark": w.ids["spark"]}, name="spark"),  # one spark as full as can be, beside its 20 newsletters
    Call("publish_edition", full_page, name="full"),  # a page as full as can be: what was kept, in a few words
    Call("read_web_page", lambda w: {"spark_id": w.ids["spark"], "url": "https://news.example/p/made-up"}),  # a 3 MB page's first page of text
    Call("desk_draft", {"step": "intent", "follows": text(300)}, error=True),  # outside an interview's chat turn: 409 no_interview
    Call("list_conversations", {"limit": 200}),
    Call("read_messages", {"limit": 200}),
    Call("get_message", lambda w: {"message_id": w.ids["message"]}),
    Call("list_github_repos"),  # 300 repositories, their names as long as GitHub's
    Call("search_github", lambda w: {"repo_id": w.ids["repo"], "kind": "issue", "q": "made"}),
    Call("get_github_issue", lambda w: {"repo_id": w.ids["repo"], "number": 8}),
    Call("get_github_pull_request", lambda w: {"repo_id": w.ids["repo"], "number": 7}),
    Call("list_github_comments", lambda w: {"repo_id": w.ids["repo"], "number": 7}),
    Call("list_github_files", lambda w: {"repo_id": w.ids["repo"], "number": 7}),
    Call("get_github_diff", lambda w: {"repo_id": w.ids["repo"], "number": 7, "offset": 100_000,
                                       "version": w.agent.get(f"{API}/github/repos/{w.ids['repo']}/pulls/7/diff").json()["version"]}),
    Call("list_github_reviews", lambda w: {"repo_id": w.ids["repo"], "number": 7}),
    Call("list_github_review_comments", lambda w: {"repo_id": w.ids["repo"], "number": 7, "offset": 100}),
    Call("get_github_ci", lambda w: {"repo_id": w.ids["repo"], "number": 7}),
    Call("github_api_get", lambda w: {"repo_id": w.ids["repo"], "path": "contents/big.txt", "raw": True}),  # its first page
    Call("github_api_get", lambda w: {"repo_id": w.ids["repo"], "path": "issues/8"}, error=True, name="json"),  # GitHub's JSON over it: too_large
    # The longest comment GitHub takes, from an agent that only reads: 403 no_grant, refused before anything is asked.
    Call("comment_on_github", lambda w: {"repo_id": w.ids["repo"], "number": 7, "body": text(65_536)}, error=True),
    Call("open_github_issue", lambda w: {"repo_id": w.ids["repo"], "title": text(256), "body": text(65_536)}, error=True),  # 4d: as a comment's
    # the general write with its largest body, from this agent that only reads: refused as no_grant
    Call("github_api_write", lambda w: {"repo_id": w.ids["repo"], "method": "PUT", "path": "contents/big.txt",
                                        "body": {"message": text(256), "content": "A" * 900_000}}, error=True),
    Call("add_github_labels", lambda w: {"repo_id": w.ids["repo"], "number": 7, "labels": [f"{i:02}" + "🧠" * 48 for i in range(20)]}, error=True),
    Call("remove_github_label", lambda w: {"repo_id": w.ids["repo"], "number": 7, "name": "🧠" * 50}, error=True),
    Call("review_github_pull_request", lambda w: {  # 4e: 100 line comments, their texts and the review's 65,536 characters together
        "repo_id": w.ids["repo"], "number": 7, "commit_id": "f" * 64, "event": "REQUEST_CHANGES", "body": text(536),
        "comments": [{"path": "🧠" * 1_000, "start_line": 9_999_999_998, "line": 9_999_999_999, "side": "LEFT", "start_side": "LEFT", "body": text(650)}
                     for _ in range(100)]}, error=True),
]


def daily_edits(w: World) -> list[dict]:
    """The daily note's every line changed, in edit_note's largest list: each of its lines is there nine times in a row,
    so the nine of them are what's there once."""
    body = w.owner.get(f"{UI}/vaults/{w.vault}/notes/{DAILY}").json()["body"]
    lines = [line for line in dict.fromkeys(body.splitlines(keepends=True)) if body.count(line) == 9]
    return [{"old": line * 9, "new": (line * 9).replace("A made-up line", "An edited line")} for line in lines][:notes.EDITS_MAX]


def answer(agent: Agent, tool: str, arguments: dict) -> tuple[bool, str]:
    """(isError, the text) of one call through /mcp, as the runtime gets it."""
    r = agent.rpc("tools/call", {"name": tool, "arguments": arguments})
    if r.status_code != 200 or "result" not in r.json():
        pytest.fail(f"{tool}: not a tool's answer: {r.text[:300]}")
    return r.json()["result"]["isError"], r.json()["result"]["content"][0]["text"]


def fell_back(sent: str) -> bool:
    """Whether this is the fallback's too_large (mcp.budgeted), by its own wording: a route's own `413 too_large` (an
    image over its limit) shares the code, and is a refusal like any other."""
    return '"too_large"' in sent[:60] and f"over the {mcp.FALLBACK_MAX:,} a tool may answer" in sent


def within(call: Call, failed: bool, sent: str) -> None:
    """The budget, by design: neither the fallback's error nor its cut, and the answer at most ANSWER_MAX bytes (ERROR_MAX
    for an error). These asserts are the only ones a strict xfail takes; a call that isn't what its entry says (an error
    where it expects none, or the other way) fails outright, so a stale entry can't pass for a fixed tool."""
    too_large = failed and not call.error and fell_back(sent)
    if failed != call.error and not too_large:
        pytest.fail(f"{call.tool}: {'an error' if failed else 'no error'}, where its entry says otherwise: {sent[:300]}")
    assert not too_large and "[cut by loam" not in sent, sent[:300]
    assert len(sent.encode()) <= (mcp.ERROR_MAX if failed else mcp.ANSWER_MAX), f"{len(sent.encode()):,} bytes"


def test_within_takes_only_the_fallbacks_too_large_for_the_fallback():
    own = json.dumps({"error": {"code": "too_large", "message": "An image can be at most 10 MB"}})
    with pytest.raises(pytest.fail.Exception, match="an error, where its entry says otherwise"):
        within(Call("get_note"), True, own)  # a route's own 413: the call failed, not the budget
    net = mcp.budgeted(next(t for t in mcp.TOOLS if t.name == "get_note"), 200, "x" * (mcp.FALLBACK_MAX + 1))[1]
    with pytest.raises(AssertionError):
        within(Call("get_note"), True, net)  # the fallback's: the budget's own assert, the one a strict xfail takes


ARG_MAX = 128 * 1024  # Linux's MAX_ARG_STRLEN: a run's prompt is one command-line argument (chat.CONTEXT_BYTES)


@pytest.mark.parametrize("whole", [False, True], ids=["passage", "whole-note"])
def test_a_chat_runs_prompt_at_its_most_with_its_anchor_fits_one_command_line_argument(whole):
    """The conversation at CONTEXT_BYTES (and its line on what was left out), a change in place's passage, or a whole short note, of
    PASSAGE_MAX four-byte characters on one line, a path of 1,000 and a vault's name of 60 such characters."""
    conversation = "(999 earlier messages left out, " + "x" * 400 + ")\n\n" + "x" * chat.CONTEXT_BYTES
    a = {"vault_id": 2**63 - 1, "path": "🧠" * 1_000, "passage": "🧠" * chat.PASSAGE_MAX,
         "range_from": None if whole else 0, "range_to": None if whole else 2 * chat.PASSAGE_MAX}
    run = {"trigger": "chat", "started_at": "2026-11-18T09:00:00.000Z", "chat": conversation, "passage": passage.about(a, "🧠" * 60, None, edit=not whole)}
    assert len(bundle.run_prompt(run).encode()) <= ARG_MAX


def test_every_tool_has_an_entry():
    assert {c.tool for c in CALLS} == {t.name for t in mcp.TOOLS}


@pytest.mark.parametrize("call", [pytest.param(c, id=c.tool + (f"-{c.name}" if c.name else ""),
                                               marks=[pytest.mark.xfail(strict=True, raises=AssertionError, reason=c.over)] if c.over else [])
                                  for c in CALLS])
def test_every_tool_answers_within_the_budget(world, call):
    within(call, *answer(call.caller(world) if call.caller else world.agent, call.tool, call.args(world) if callable(call.args) else call.args))


def test_a_large_note_read_in_pages_through_mcp_is_its_text_exactly(world):
    """The 400 KB index, with emoji in its rows, a page a call, each within the budget by design; the hub's 2,000
    backlinks are its first 50 and their total."""
    blob, pages, offset = large_notes()[INDEX], [], 0
    assert "🧩" in blob
    while offset is not None:
        failed, sent = answer(world.agent, "get_note", {"vault_id": world.vault, "path": INDEX, "offset": offset})
        page = json.loads(sent)
        assert not failed and len(sent.encode()) <= mcp.ANSWER_MAX and "text" not in page
        assert page["etag"] == world.etag(INDEX) and page["length"] == len(blob) and page["size"] == len(blob.encode())
        pages, offset = pages + [page["body"]], page["next_offset"]
    assert "".join(pages) == blob and 10 < len(pages) < 20
    hub = json.loads(answer(world.agent, "get_note", {"vault_id": world.vault, "path": HUB})[1])
    assert len(hub["backlinks"]) == 50 and hub["backlinks_total"] >= 2_000


def test_briefing_inputs_pages_its_newsletters_through_mcp_each_once(world):
    """The day's newsletters, the CJK one at its most first and nine long ones after it, each page within the budget
    by design, together each newsletter once, newest first, as many as the configuration reads (10); each cut to its start
    in bytes, and saying so, and the one a page holds cut further where the day beside it leaves less room."""
    got, offset, pages, first = [], 0, 0, None
    while offset is not None:
        failed, sent = answer(world.agent, "briefing_inputs", {"limit": 20, "offset": offset})
        page = json.loads(sent)
        assert not failed and len(sent.encode()) <= mcp.ANSWER_MAX, f"{len(sent.encode()):,} bytes"
        assert page["emails_total"] == 10 and len(page["briefing"]["sections"]) == briefing_config.SECTIONS_MAX - 1  # all but To do
        got, offset, pages, first = got + page["emails"], page["emails_next_offset"], pages + 1, first or page
    assert len({e["id"] for e in got}) == len(got) == 10 and pages > 1
    assert [e["saved_at"] for e in got] == sorted((e["saved_at"] for e in got), reverse=True)
    cjk = got[0]  # alone on its page beside the day at its most: its text yields to it, cut further than TEXT_BYTES, once
    # the shortlist has given way to its floor, and keeps the page's share
    assert cjk["text"].startswith("字") and cjk["text"].endswith(briefing.TRUNCATED) and 4_000 < len(cjk["text"].encode()) < briefing.TEXT_BYTES
    assert len(first["highlights"]) <= briefing.SHORTLIST_FLOOR
    assert cjk["title"].startswith("長い手紙") and cjk["title"].endswith("…") and len(cjk["title"].encode()) <= briefing.TITLE_BYTES
    assert all(len(cjk[k].encode()) <= briefing.NAME_BYTES for k in ("author", "site_name"))
    assert cjk["url"].startswith("https://letter.example/") and all(e["text"].endswith(briefing.TRUNCATED) for e in got)


def test_briefing_inputs_day_at_its_most_keeps_to_its_shares_on_every_page_through_mcp(world):
    """DAY_FULL tasks and meetings of today with every field at its most (and create_goal's task, when it has run on
    this worker): to the agent the goals of the period and the first of the rest within what's left beside the page's
    share and `briefing`, each list at least its floor, the same on every page, each field cut in bytes and saying so,
    and the totals counting what's left out."""
    pages = [json.loads(answer(world.agent, "briefing_inputs", {"limit": 20, "offset": o})[1]) for o in (0, 1)]
    assert all((p["tasks"], p["events"], p["tasks_total"], p["events_total"]) == (pages[0]["tasks"], pages[0]["events"], pages[0]["tasks_total"],
                                                                                    pages[0]["events_total"]) for p in pages)
    day, tasks, events = pages[0], pages[0]["tasks"], pages[0]["events"]
    left = mcp.ANSWER_MAX - briefing.PAGE_BYTES - briefing.answer_size(day["briefing"])
    assert briefing.answer_size(tasks) + briefing.answer_size(events) <= left and any(t["horizon"] == "month" for t in tasks)
    assert briefing.answer_size(tasks) > briefing.TASKS_BYTES - 1_600 and briefing.answer_size(events) > briefing.EVENTS_BYTES - 2_600  # a full one short
    assert day["tasks_total"] > DAY_FULL > len(tasks) > 0 and day["events_total"] > DAY_FULL > len(events) > 0  # and the month's goal, the standup
    ours = [t for t in tasks if t["title"].startswith("A made-up task of today")]
    assert ours and all(t["title"].endswith("…") and t["tags"][-1] == "…" and t["notes"].endswith(briefing.TRUNCATED) for t in ours)
    assert {t["title"][24] for t in ours} >= {"0", "1"}  # both scripts: their fields fit in bytes, whatever the order
    assert all(e["title"].endswith("…") and e["description"].endswith(briefing.TRUNCATED) for e in events)


def test_an_ingest_source_too_large_to_send_comes_alone_and_its_pages_through_mcp_are_its_text_exactly(world):
    """The 60 KB daily note is a batch of its own, its text left for get_note, which pages it back whole at the
    source's sha; a source that names 300 notes comes with the first 50 of its candidates, by title, then path, and their
    total."""
    w = world
    failed, sent = answer(w.agent, "ingest_inputs", {"job": "long"})
    got = json.loads(sent)
    assert not failed and len(sent.encode()) <= mcp.ANSWER_MAX
    [source] = got["sources"]
    blob = w.owner.get(f"{UI}/vaults/{w.vault}/notes/{DAILY}").json()["body"]  # as large_notes() has it, or as edit_note left it
    assert (source["path"], source["paged"], source["text"], source["truncated"], source["length"]) == (DAILY, True, None, False, len(blob))
    assert source["sha"] == w.etag(DAILY)
    pages, offset = [], 0
    while offset is not None:
        page = json.loads(answer(w.agent, "get_note", {"vault_id": w.vault, "path": DAILY, "offset": offset})[1])
        assert page["etag"] == source["sha"]
        pages, offset = pages + [page["body"]], page["next_offset"]
    assert "".join(pages) == blob and len(pages) >= 2
    first = json.loads(answer(w.agent, "ingest_inputs", {"job": "inputs"})[1])["sources"][0]
    assert first["path"] == SOURCE and first["paged"] is False and first["text"] == vault_text(large_notes()[SOURCE])
    assert first["candidates_total"] == 300 and len(first["candidates"]) == 50
    assert [c["path"] for c in first["candidates"]] == sorted(c["path"] for c in first["candidates"]) and {c["matched"] for c in first["candidates"]} <= {
        c["title"] for c in first["candidates"]}  # each by its title


def vault_text(note: str) -> str:
    """A note's text after its frontmatter, as a source carries it."""
    return vault.frontmatter(note)[1]


def pages(agent: Agent, tool: str, args: dict, key: str, follow: Callable[[dict], dict | None]) -> list:
    """Every page of a list through /mcp, each within the budget by design, its `key` joined: `follow` gives the next
    call's arguments from a page, or None after the last."""
    out, call = [], args
    while call is not None:
        failed, sent = answer(agent, tool, call)
        assert not failed and len(sent.encode()) <= mcp.ANSWER_MAX, sent[:300]
        page = json.loads(sent)
        assert page[key], f"{tool}: an empty page before the last"
        out, call = out + page[key], follow(page)
    return out


def test_every_list_read_in_pages_through_mcp_is_the_whole_list_and_your_session_gets_it_in_one(world):
    """A page holds as many as fit, and reading on from it (next_offset, or a cursor with `more`) misses and repeats
    nothing; /ui/api answers as it did, `limit` alone."""
    w, goal = world, world.ids["goal"]
    whole = w.owner.get(f"{UI}/goals/{goal}/comments").json()
    assert whole["next_offset"] is None and len(whole["comments"]) == whole["total"] > 200
    got = pages(w.agent, "list_comments", {"goal_id": goal}, "comments", lambda p: None if p["next_offset"] is None else {"goal_id": goal, "offset": p["next_offset"]})
    assert [c["id"] for c in got] == [c["id"] for c in whole["comments"]]
    listed = [c["id"] for o in (0, 500) for c in w.owner.get(f"{UI}/contacts", params={"limit": 500, "offset": o}).json()["contacts"]]
    got = pages(w.agent, "list_contacts", {"limit": 500}, "contacts", lambda p: None if p["next_offset"] is None else {"limit": 500, "offset": p["next_offset"]})
    assert len(listed) >= 800 and [c["id"] for c in got] == listed  # `limit` is a page's most: reading on reads them all
    few = [c["id"] for c in w.owner.get(f"{UI}/contacts", params={"q": "Person 49"}).json()["contacts"]]  # 49 and 490 to 499
    got = pages(w.agent, "list_contacts", {"q": "Person 49", "limit": 2}, "contacts",
                lambda p: None if p["next_offset"] is None else {"q": "Person 49", "limit": 2, "offset": p["next_offset"]})
    assert len(few) == 11 and [c["id"] for c in got] == few  # a full page that fits isn't taken for the last
    conversations = pages(w.agent, "list_conversations", {"limit": 50}, "conversations",
                          lambda p: None if p["next_offset"] is None else {"limit": 50, "offset": p["next_offset"]})
    assert len({c["conversation"] for c in conversations}) == len(conversations) >= 200
    history = w.owner.get(f"{UI}/contacts/{w.ids['contact']}/history", params={"limit": 500}).json()
    assert len(history["history"]) >= 100 and history["more"] is False
    got = pages(w.agent, "list_contact_history", {"contact_id": w.ids["contact"], "limit": 500}, "history",
                lambda p: {"contact_id": w.ids["contact"], "limit": 500, "before": p["history"][-1]["id"]} if p["more"] else None)
    assert [e["id"] for e in got] == [e["id"] for e in history["history"]]
    items = pages(w.agent, "list_inbox", {"limit": 200}, "items", lambda p: {"limit": 200, "since": p["cursor"]} if p["more"] else None)
    assert [i["id"] for i in items] == sorted({i["id"] for i in items}) and len(items) >= 199  # 200 assigned, one done since
    messages = pages(w.agent, "read_messages", {"limit": 200}, "messages", lambda p: {"limit": 200, "since": p["cursor"]} if p["more"] else None)
    assert [m["id"] for m in messages] == sorted({m["id"] for m in messages}) and len(messages) >= 200
    few = json.loads(answer(w.agent, "read_messages", {"limit": 2})[1])
    assert [m["id"] for m in few["messages"]] == [m["id"] for m in messages[:2]] and few["more"] is True  # a full page that fits isn't taken for the last
    widest = messages[0]  # its envelope's first SHOWN of each, and their totals
    assert (len(widest["to"]), widest["to_total"], len(widest["cc"]), widest["cc_total"], len(widest["attachments"]), widest["attachments_total"]) == (
        inbound.SHOWN, 100, inbound.SHOWN, 100, inbound.SHOWN, 100)
    book = w.owner.get(f"{UI}/reading/highlights", params={"document_id": w.ids["book"], "limit": 200}).json()["highlights"]
    got = pages(w.agent, "list_highlights", {"document_id": w.ids["book"], "limit": 200}, "highlights",
                lambda p: None if p["next_offset"] is None else {"document_id": w.ids["book"], "limit": 200, "offset": p["next_offset"]})
    assert len(book) == 200 and [h["id"] for h in got] == [h["id"] for h in book]
    got = pages(w.agent, "list_highlights", {"document_id": w.ids["book"], "limit": 50}, "highlights",
                lambda p: None if p["next_offset"] is None else {"document_id": w.ids["book"], "limit": 50, "offset": p["next_offset"]})
    assert [h["id"] for h in got] == [h["id"] for h in book]  # a full page of 50 that fits reads on (the feed's: test_favorites)
    hits = pages(w.agent, "search", {"q": "made", "limit": 20}, "groups", lambda p: None if p["next_offset"] is None else {"q": "made", "limit": 20, "offset": p["next_offset"]})
    found = [(g["kind"], h["id"]) for g in hits for h in g["hits"]]
    kinds = [k for k, _ in found]
    runs = [k for n, k in enumerate(kinds) if n == 0 or kinds[n - 1] != k]  # kind by kind: each kind's hits together
    assert len(set(found)) == len(found) > 20 and len(runs) == len(set(runs)) and max(map(kinds.count, set(kinds))) <= 20


def test_vault_changes_read_on_from_a_page_the_budget_cut_miss_none(world, monkeypatch):
    """A page that ends because the next commit doesn't fit hands out that page's last commit as `cursor`, so the
    next page starts after it."""
    w = world
    start = w.agent.get(f"{API}/vaults/{w.vault}/changes").json()["cursor"]
    made = []
    for n in range(6):
        path = f"Inputs/Paged {n}.md"
        r = w.owner.put(f"{UI}/vaults/{w.vault}/notes/{path}", json={"body": f"# Paged {n}\n\n{text(200)}\n"})
        assert r.status_code == 201, r.text
        made.append(path)
    monkeypatch.setattr(notes, "ANSWER_MAX", 500)  # a commit or two a page
    got, call, n = [], {"since": start, "limit": 200}, 0
    while call is not None:
        page = w.agent.get(f"{API}/vaults/{w.vault}/changes", params=call).json()
        got, call, n = got + page["changes"], (call | {"since": page["cursor"]}) if page["more"] else None, n + 1
    assert [p for c in got for p in c["paths"]] == made and n >= 3


def test_a_message_and_an_article_read_in_pages_through_mcp_are_their_text_exactly(world):
    w, body, offset = world, [], 0
    while offset is not None:
        failed, sent = answer(w.agent, "get_message", {"message_id": w.ids["message"], "offset": offset})
        assert not failed and len(sent.encode()) <= mcp.ANSWER_MAX
        page = json.loads(sent)
        body, offset = body + [page["content"]["body"]], page["next_offset"]
    assert "".join(body) == text(200_000)[:100_000] and page["content"]["length"] == 100_000 and len(body) >= 3
    article, offset = [], 0
    while offset is not None:
        page = json.loads(answer(w.agent, "get_document", {"document_id": w.ids["article"], "format": "text", "offset": offset})[1])
        article, offset = article + [page["text"]], page["next_offset"]
    assert "".join(article).strip() == text(300_000).strip() and len(article) > 7
    assert "highlights" not in page


def test_a_field_over_its_byte_cap_is_refused_on_both_surfaces_naming_the_cap_and_what_is_stored_reads_as_it_is(world):
    """A goal's notes, a contact's context and a comment at most 30,000 bytes as UTF-8, one constant each; your
    session's write is refused the same way, its message for the page's toast."""
    w, over = world, "🧠" * 7_501  # 30,004 bytes, 7,501 characters: under every limit in characters
    for client, base in ((w.agent, API), (w.owner, UI)):
        for path, body in ((f"{base}/goals/{w.ids['goal']}", {"notes_md": over}), (f"{base}/contacts/{w.ids['contact']}", {"context_md": over}),
                           (f"{base}/goals/{w.ids['goal']}/comments", {"body_md": over})):
            r = (client.patch if "comments" not in path else client.post)(path, json=body)
            field_ = next(iter(body))
            assert r.status_code == 422 and r.json()["error"]["message"] == (
                f"{field_}: at most 30,000 bytes as UTF-8 (an emoji takes 4, an accented letter 2); this is 30,004: shorten it"), r.text
    assert (goals.NOTES_BYTES, contacts.CONTEXT_BYTES, comments.BODY_BYTES) == (30_000, 30_000, 30_000)
    assert w.owner.get(f"{UI}/goals/{w.ids['goal']}").json()["notes_md"] == NOTES  # at the cap: kept, and read whole


def test_an_ambiguous_moment_fits_an_error_with_as_many_candidates_as_fit_and_their_total(world):
    """Left to your owner (the default, 202), it's the decision's id alone (ADR 0066: the agent reads no
    candidate); picked by the agent (ask_owner false, 409), its candidates fit an error's budget, with their total."""
    moment = {"name": "Made-up Twin", "text": "Met at the fair.", "tag": "work", "source": {"kind": "goal", "id": world.ids["goal"]}}
    failed, sent = answer(world.agent, "contact_moment", moment)
    asked = json.loads(sent)
    assert not failed and set(asked) == {"review_id", "message"} and len(sent.encode()) <= mcp.ERROR_MAX
    failed, sent = answer(world.agent, "contact_moment", moment | {"text": "Met again.", "ask_owner": False})
    error = json.loads(sent)
    assert failed and error["error"]["code"] == "ambiguous" and error["candidates_total"] == 300 and 0 < len(error["candidates"]) < 300
    assert set(error["candidates"][0]) == {"id", "name", "email", "company", "role", "last_contact"}  # never their context
    assert f"or {300 - len(error['candidates'])} more" in error["error"]["message"] and len(sent.encode()) <= mcp.ERROR_MAX


# --- the fallback ---------------------------------------------------------------------------------------------------


def test_an_answer_over_the_fallbacks_limit_is_a_too_large_error_that_says_how_to_ask_for_less(world, monkeypatch, caplog):
    sizes = {}

    async def route(request, tool, arguments):
        return 200, json.dumps({"notes": ["🧠" * (sizes[tool.name] // 4)]})[:sizes[tool.name]]
    monkeypatch.setattr(mcp, "call", route)
    sizes |= {name: mcp.FALLBACK_MAX + 1 for name in ("get_document", "list_events", "get_goal", "append_note", "lint_note")}
    failed, sent = answer(world.agent, "get_document", {"document_id": "x", "format": "text"})
    assert failed and len(sent.encode()) < 300
    error = json.loads(sent)["error"]
    assert error["code"] == "too_large" and "with offset, max_chars." in error["message"] and f"{mcp.FALLBACK_MAX:,}" in error["message"]
    assert "MCP get_document: an answer of" in caplog.text
    assert "with offset, from, to." in json.loads(answer(world.agent, "list_events", {"from": "2026-01-01", "to": "2027-01-01"})[1])["error"]["message"]
    assert "get_goal has no argument to ask for less" in json.loads(answer(world.agent, "get_goal", {"goal_id": "x"})[1])["error"]["message"]
    for tool, args in (("append_note", {"vault_id": 1, "path": "a.md", "append": "x"}), ("lint_note", {"vault_id": 1, "path": "a.md", "body": "x"})):
        message = json.loads(answer(world.agent, tool, args)[1])["error"]["message"]  # a write and a read by POST: true of both
        assert message.startswith("The call succeeded, and anything it changes was changed") and "Don't make the call again." in message


def test_an_answer_over_the_design_budget_but_under_the_fallbacks_limit_reaches_the_agent_and_still_fails_the_budget(world, monkeypatch):
    """Nothing at or under FALLBACK_MAX is refused that wasn't before; the every-tool test holds tools to ANSWER_MAX."""
    text = json.dumps({"notes": ["x" * mcp.FALLBACK_MAX]})[:mcp.FALLBACK_MAX]

    async def route(request, tool, arguments):
        return 200, text
    monkeypatch.setattr(mcp, "call", route)
    assert answer(world.agent, "list_documents", {}) == (False, text)
    with pytest.raises(AssertionError, match=f"{mcp.FALLBACK_MAX:,} bytes"):
        within(Call("list_documents"), False, text)
    # At or under both runtimes' limits for any text (Claude Code's 50,000 UTF-16 units, never more than its bytes; OpenCode's
    # 51,200 bytes), so it refused nothing at or under it before; from 48,001 bytes to those limits is the headroom's price.
    assert mcp.ANSWER_MAX < mcp.FALLBACK_MAX <= 50_000 < 51_200


def test_an_error_over_budget_keeps_only_its_code_and_message_never_part_of_a_note(world, monkeypatch):
    """A 412 with the note as it is now, too long for an error: what's left can't be merged into (no etag, no body)."""
    bodies = {"write_note": json.dumps({"error": {"code": "stale", "message": "The note changed since you read it: write again with its etag"},
                                        "note": {"path": "a.md", "etag": "a" * 40, "body": "🧠 a note " * 5_000}}, ensure_ascii=False),
              "update_goal": json.dumps({"error": {"code": "invalid", "message": "é" * 20_000}}),
              "add_comment": "<html>" + "a proxy's page " * 1_000}

    async def route(request, tool, arguments):
        return 412 if tool.name == "write_note" else 502, bodies[tool.name]
    monkeypatch.setattr(mcp, "call", route)
    failed, sent = answer(world.agent, "write_note", {"vault_id": 1, "path": "a.md", "body": "x"})
    assert failed and len(sent.encode()) < 500 and json.loads(sent).keys() == {"error"}
    assert "etag\"" not in sent and "a" * 40 not in sent and "a note" not in sent
    error = json.loads(sent)["error"]
    assert error["code"] == "stale" and error["message"].startswith("The note changed since you read it")
    assert f"this error was {len(bodies['write_note'].encode()):,} bytes" in error["message"] and "read again what you meant to change" in error["message"]
    failed, sent = answer(world.agent, "update_goal", {"goal_id": "x"})  # a message too long itself: cut, the JSON whole
    assert failed and mcp.ERROR_MAX - 6 < len(sent.encode()) <= mcp.ERROR_MAX and json.loads(sent)["error"]["code"] == "invalid"
    failed, sent = answer(world.agent, "add_comment", {"goal_id": "x", "body_md": "x"})  # not loam's error: its start, as text
    assert failed and len(sent.encode()) <= mcp.ERROR_MAX and sent.startswith("<html>a proxy's page") and "[cut by loam" in sent
    assert mcp.budgeted(mcp.TOOLS[0], 412, bodies["write_note"][:100]) == (True, bodies["write_note"][:100])  # within it: as it was


def test_one_desk_spark_at_its_most_fits_the_design_budget_with_a_candidate(world):
    """The Desk: one due spark's answer with every field at its most (a brief of 17 lines of 600 bytes, a 399-byte
    note path, a 60-emoji name, 8 messages, 10 verdicts, 10 wanted, a check-in, an archive of 10, and a first candidate whose title,
    text, source and sender are as long as they're kept) is within ANSWER_MAX, not only FALLBACK_MAX."""
    failed, text = answer(world.agent, "desk_inputs", {"spark": world.ids["spark"]})
    found = json.loads(text)
    assert not failed and found["candidates"] and len(text.encode()) <= mcp.ANSWER_MAX, len(text.encode())
    print(f"one Desk spark at its most: {len(text.encode()):,} bytes")
