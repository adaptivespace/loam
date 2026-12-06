"""Systemwide search's speed: p95 under 150 ms on a production-sized seed, through the owner's route: 5,000 goals with notes (300 of them recurring) and comments, contacts with history, 2,500 Reader articles of 4–64 KB with their highlights, a calendar's events (some recurring)
and a mailbox's 30 days. An agent with goals `assigned` searches the same seed.

`make test` asserts the median only (MEDIAN_MS; about 20 ms on the dev machine): a loaded machine moves the tail, a
slow query plan moves the median too. It prints the p95; the bound on it is asserted with LOAM_SEARCH_BENCH=1, on a
quiet machine: `LOAM_SEARCH_BENCH=1 uv run pytest -q -s tests/test_search_speed.py`.
"""

import json
import os
import random
import statistics
import time
from contextlib import closing

from fastapi.testclient import TestClient

from conftest import BASE
from loam import db, goals


SIZE = {"goals": 5000, "recurring": 300, "comments": 3000, "contacts": 400, "articles": 2500, "highlights": 4000, "events": 3000, "messages": 3000}
P95_MS = 150  # the bound, asserted with LOAM_SEARCH_BENCH=1
# Asserted in make test, beside other workers on whatever machine runs it: about 20 ms on the dev machine, 47–56 ms
# on GitHub's runners. It moves when every query slows (the full-text index bypassed: about 4x); a scan per hit or a
# lost prefix index moves only the tail, which the bench (LOAM_SEARCH_BENCH=1, P95_MS) asserts.
MEDIAN_MS = 100


def vocabulary(rng: random.Random, n: int = 4000) -> list[str]:
    common = "the and for with from that this about plan call email review meeting project trip notes draft".split()
    letters = "abcdefghijklmnopqrstuvwxyzäöüé"
    return common + ["".join(rng.choice(letters) for _ in range(rng.randint(3, 11))) for _ in range(n)]


def text(rng: random.Random, words: list[str], n: int) -> str:
    # Zipf-like: a few words are everywhere, most are rare, as in prose.
    return " ".join(words[min(int(rng.paretovariate(0.9)) - 1, len(words) - 1)] for _ in range(n))


def seed_reader(conn, rng: random.Random, words: list[str]) -> None:
    """A library: articles of 4–64 KB of HTML (newsletters), a tenth archived (details only), and highlights."""
    now = goals.now_iso()
    with db.write(conn):
        iid = conn.execute("INSERT INTO integration (kind, name, permission, enabled, created_at, modified_at)"
                           " VALUES ('library', 'Library', 'read_write', 1, ?, ?)", (now, now)).lastrowid
        sid = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'library', 'Library')",
                           (iid,)).lastrowid
        item = ("INSERT INTO item (source_id, remote_key, item_type, title, content_hash, data_json, fetched_at)"
                " VALUES (?, ?, 'reading', ?, 'h', ?, ?)")
        docs = []
        for i in range(SIZE["articles"]):
            doc, title, archived = f"doc{i:06d}", text(rng, words, rng.randint(3, 9)).capitalize(), rng.random() < 0.1
            data = {"title": title, "author": text(rng, words, 2).title(), "site_name": f"{rng.choice(words)}.example",
                    "location": "archive" if archived else "new"}
            conn.execute(item, (sid, f"doc:{doc}", title, json.dumps(data), now))
            if not archived:
                size, paragraphs = rng.randint(4_000, 64_000), []
                while sum(map(len, paragraphs)) < size:
                    paragraphs.append(f"<p>{text(rng, words, rng.randint(30, 120))}</p>")
                conn.execute(item, (sid, f"text:{doc}", "", json.dumps({"html": "".join(paragraphs)}), now))
            docs.append(doc)
        for i in range(SIZE["highlights"]):
            data = {"parent_id": rng.choice(docs), "content": text(rng, words, rng.randint(8, 60)),
                    "notes": text(rng, words, rng.randint(3, 20)) if rng.random() < 0.3 else ""}
            conn.execute(item, (sid, f"hl:hl{i:06d}", data["content"][:200], json.dumps(data), now))


def seed_calendar(conn, rng: random.Random, words: list[str]) -> None:
    """A calendar's window: meetings with a location and, for half of them, a description; a tenth are instances of
    weekly series of ten (a hit stands for its series as its next instance: each costs a lookup)."""
    now = goals.now_iso()
    with db.write(conn):
        iid = conn.execute("INSERT INTO integration (kind, name, permission, enabled, created_at, modified_at)"
                           " VALUES ('ics', 'Work', 'read', 1, ?, ?)", (now, now)).lastrowid
        sid = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'work', 'Work')", (iid,)).lastrowid
        event = ("INSERT INTO item (source_id, remote_key, item_type, title, starts_at, ends_at, location, content_hash, data_json,"
                 " fetched_at) VALUES (?, ?, 'event', ?, ?, ?, ?, 'h', ?, ?)")
        single = SIZE["events"] * 9 // 10
        for i in range(single):
            data = {"uid": f"e{i}", "description": text(rng, words, rng.randint(5, 100)) if rng.random() < 0.5 else None}
            conn.execute(event, (sid, f"e{i}", text(rng, words, rng.randint(2, 6)).capitalize(), f"2026-{rng.randint(1, 12):02d}-10T09:00:00.000Z",
                                 f"2026-{rng.randint(1, 12):02d}-10T10:00:00.000Z", f"Room {rng.randint(1, 40)}", json.dumps(data), now))
        for s in range((SIZE["events"] - single) // 10):
            title, description = text(rng, words, rng.randint(2, 6)).capitalize(), text(rng, words, rng.randint(5, 60))
            for week in range(10):
                data = {"uid": f"series{s}", "series": True, "description": description}
                conn.execute(event, (sid, f"series{s}:{week}", title, f"2026-{9 + week // 4:02d}-{1 + 7 * (week % 4):02d}T09:00:00.000Z",
                                     f"2026-{9 + week // 4:02d}-{1 + 7 * (week % 4):02d}T10:00:00.000Z", "Room 1", json.dumps(data), now))


def seed_mail(conn, rng: random.Random, words: list[str]) -> None:
    """One of your mailboxes: 30 days of messages, sender, subject and snippet, as loam keeps them."""
    now = goals.now_iso()
    with db.write(conn):
        iid = conn.execute("INSERT INTO integration (kind, name, permission, enabled, created_at, modified_at)"
                           " VALUES ('imap-smtp', 'Mail', 'read', 1, ?, ?)", (now, now)).lastrowid
        conn.execute("INSERT INTO account (integration_id, type, level, ceiling) VALUES (?, 'yours', 'restricted', 'read')", (iid,))
        sid = conn.execute("INSERT INTO integration_source (integration_id, remote_id, name) VALUES (?, 'INBOX', 'Inbox')", (iid,)).lastrowid
        for i in range(SIZE["messages"]):
            subject = text(rng, words, rng.randint(2, 9)).capitalize()
            data = {"sender": {"address": f"{rng.choice(words)}@{rng.choice(words)}.example"}, "subject": subject,
                    "snippet": text(rng, words, rng.randint(10, 40))}
            conn.execute("INSERT INTO item (source_id, remote_key, item_type, title, starts_at, content_hash, data_json, fetched_at)"
                         " VALUES (?, ?, 'message', ?, ?, 'h', ?, ?)", (sid, f"1:{i}", subject, now, json.dumps(data), now))


def seed_planner(conn, rng: random.Random, words: list[str]) -> list[str]:
    """Goals (some recurring), comments and contacts with history; returns the goals' ids."""
    now = goals.now_iso()
    horizons = ["day"] * 6 + ["week", "month", "quarter", "year", "life"]
    with db.write(conn):
        ids = []
        for i in range(SIZE["goals"]):
            gid, h = goals.new_ulid(), rng.choice(horizons)
            start = None if h == "life" else f"202{rng.randint(4, 7)}-{rng.randint(1, 12):02d}-01"
            notes = text(rng, words, rng.randint(20, 300)) if rng.random() < 0.3 else ""
            conn.execute("INSERT INTO goal (id, title, notes_md, horizon, period_start, sort_period, created_at, modified_at, done_date)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (gid, text(rng, words, rng.randint(2, 8)).capitalize(), notes, h, start, i, now, now,
                          start if rng.random() < 0.6 else None))
            ids.append(gid)
        for _ in range(SIZE["recurring"]):  # a hit stands for its series as its current occurrence: each costs an expansion
            start = f"2026-{rng.randint(1, 9):02d}-{rng.randint(1, 28):02d}"
            conn.execute("INSERT INTO goal (id, title, notes_md, horizon, period_start, sort_period, created_at, modified_at, recur_freq,"
                         " recur_anchor) VALUES (?, ?, ?, 'day', ?, 0, ?, ?, ?, ?)",
                         (goals.new_ulid(), text(rng, words, rng.randint(2, 6)).capitalize(), text(rng, words, rng.randint(0, 40)), start,
                          now, now, rng.choice(["daily", "weekly", "monthly"]), start))
        for _ in range(SIZE["comments"]):
            conn.execute("INSERT INTO comment (id, goal_id, author_id, body_md, created_at) VALUES (?, ?, 0, ?, ?)",
                         (goals.new_ulid(), rng.choice(ids), text(rng, words, rng.randint(5, 80)), now))
        for _ in range(SIZE["contacts"]):
            cid = goals.new_ulid()
            conn.execute("INSERT INTO contact (id, name, company, email, context_md, created_at, modified_at, created_by_id, modified_by_id)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0)",
                         (cid, text(rng, words, 2).title(), text(rng, words, 1), f"{rng.choice(words)}@example.com",
                          text(rng, words, rng.randint(0, 120)), now, now))
            for _ in range(rng.randint(0, 20)):
                conn.execute("INSERT INTO contact_entry (id, contact_id, day, text, author_id, created_at) VALUES (?, ?, '2026-10-01', ?, 0, ?)",
                             (goals.new_ulid(), cid, text(rng, words, rng.randint(5, 40)), now))
    return ids


def queries(rng: random.Random, words: list[str]) -> list[str]:
    """What typing looks like: each word's prefixes from two letters, common and rare words, and two-word queries."""
    picks = words[:20] + rng.sample(words[20:200], 15) + rng.sample(words[200:], 15)
    typed = [w[:n] for w in picks for n in range(2, len(w) + 1)]
    return typed + [f"{a} {b[:3]}" for a, b in zip(rng.sample(picks, 25), rng.sample(picks, 25))]


def measure(client, qs: list[str], path: str = "/ui/api/search") -> list[tuple[float, str]]:
    """(milliseconds, query) for each query, through the route."""
    for q in qs[:10]:  # warm the page cache
        client.get(path, params={"q": q})
    out = []
    for q in qs:
        t = time.perf_counter()
        r = client.get(path, params={"q": q})
        out.append(((time.perf_counter() - t) * 1000, q))
        assert r.status_code == 200, r.text
    return out


def summary(timed: list[tuple[float, str]]) -> tuple[float, float, str]:
    """(median, p95, a line saying so with the slowest queries)."""
    timed = sorted(timed)
    ms = [m for m, _ in timed]
    median, p95 = statistics.median(ms), ms[int(len(ms) * 0.95) - 1]
    return median, p95, (f"{len(ms)} queries: median {median:.1f} ms, p95 {p95:.1f} ms, max {ms[-1]:.1f} ms;"
                         f" slowest {[(q, round(m)) for m, q in timed[-3:]]}")


def test_search_is_fast_on_a_production_sized_seed(owner, settings, app, mint):
    rng = random.Random(118)
    words = vocabulary(rng)
    with closing(db.connect(settings.db_path)) as conn:
        t = time.perf_counter()
        ids = seed_planner(conn, rng, words)
        seed_reader(conn, rng, words)
        seed_calendar(conn, rng, words)
        seed_mail(conn, rng, words)
        seeded = time.perf_counter() - t
        size = conn.execute("SELECT page_count * page_size / 1e6 FROM pragma_page_count(), pragma_page_size()").fetchone()[0]
        docs = dict(conn.execute("SELECT kind, count(*) FROM search_doc GROUP BY kind").fetchall())
    # An agent with goals `assigned` (its own 50 of them) and reading: what it can't see costs it skipping.
    assistant = mint("assistant", "assigned", "write", "reading")
    with closing(db.connect(settings.db_path)) as conn, db.write(conn):
        conn.executemany("UPDATE goal SET assignee_id = ? WHERE id = ?", [(assistant["agent_id"], g) for g in ids[:50]])
    qs = queries(rng, words)
    median, p95, line = summary(measure(owner, qs))
    print(f"\nseeded {SIZE} in {seeded:.1f} s ({size:.0f} MB); documents {docs}\nyours: {line}")
    with TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {assistant['token']}"}) as agent:
        a_median, a_p95, a_line = summary(measure(agent, qs, "/api/v1/search"))
    print(f"an agent's: {a_line}")
    assert median < MEDIAN_MS and a_median < MEDIAN_MS
    if os.environ.get("LOAM_SEARCH_BENCH"):
        assert p95 < P95_MS and a_p95 < P95_MS
