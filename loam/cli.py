"""Owner commands inside the container: `loam setup-link` for the first run's link (install.sh,
scripts/setup-link.sh), `loam reset-password | reset-totp | unlock` (docs/OPERATIONS.md §F),
`loam backup | restore <path>` and `loam export` (docs/OPERATIONS.md B4–B5), `loam restore --offline` with loam stopped
(loam.offline_restore), `loam attachments-check | attachment-put <id> |
attachments-cleanup | drill-attachment | drill-notes <step>` for the backup scripts, `loam integration check <id>` (docs/OPERATIONS.md D5),
`loam memory check | export | eval | backfill | usage` against your Honcho (docs/OPERATIONS.md L), and `loam agents | run-now <id> | orchestrator-token | runs <id>
| runner-check-agent | runner-check-clear` for the agent-run scripts, `loam openai-login` to sign loam in to your
ChatGPT subscription and `loam openai-models` for the models it offers (docs/OPERATIONS.md H), `loam integration add-granola`
and `loam granola-login` to connect Granola (docs/OPERATIONS.md O), `loam outlook-mail-login` to sign an Outlook.com account in
(docs/OPERATIONS.md I8), `loam skill-import | skills | skills-check` for your skill library (docs/OPERATIONS.md P), and `loam integration
add-mattermost` for an agent's own Mattermost account (docs/OPERATIONS.md Q), and `loam snipd-login` and `loam snipd-check` for scripts/snipd-login.sh and
scripts/snipd-check.sh (docs/OPERATIONS.md J12), `loam link-reading` for scripts/link-reading-sources.sh (J13), `loam github act-check` for scripts/github-act-check.sh (docs/OPERATIONS.md R5),
and `loam update-take | update-status <text>` for the host's update watcher (ADR 0070)."""

import argparse
import csv
import difflib
import getpass
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import signal
import tarfile
import tempfile
import time
import urllib.parse
from contextlib import closing, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pyotp
import segno
from cryptography.fernet import Fernet

from loam import agents, attachments, auth, briefing, bundle, chatgpt, db, desk, gateway, goals, instance, levels, mcp, memory, note_reading, notes_backup, offline_restore, private_rules, providers, releases, runs, search, secrets, skills, tokens
from loam.backups import PRIVATE, backup, database_file  # `loam backup`'s copy, loam's scheduled backups' too
from loam.config import Settings
from loam.errors import NotFound
from loam.http import ApiError

NO_OWNER = "No owner account yet; finish setup in the browser first"


def reset_password(conn: sqlite3.Connection, password: str) -> None:
    """Set a new password and revoke every session. Raises ValueError (too short) or LookupError (no owner)."""
    password_hash = auth.hash_password(password)
    with conn:
        if conn.execute("UPDATE owner SET password_hash = ? WHERE id = 1", (password_hash,)).rowcount != 1:
            raise LookupError(NO_OWNER)
        auth.revoke_all_sessions(conn)


def reset_totp(conn: sqlite3.Connection, fernet: Fernet, secret: str, code: str) -> bool:
    """Save a new TOTP secret only if `code` proves the authenticator has it; revokes every session."""
    step = auth.match_totp(secret, code, after=-1)
    if step is None:
        return False
    with conn:
        if conn.execute(
            "UPDATE owner SET totp_secret_enc = ?, totp_last_counter = ? WHERE id = 1",
            (fernet.encrypt(secret.encode()).decode(), step),
        ).rowcount != 1:
            raise LookupError(NO_OWNER)
        auth.revoke_all_sessions(conn)
    return True


def unlock(conn: sqlite3.Connection) -> int:
    """End every IP and account lockout. Attempts stay in the log, marked cleared. Returns rows marked."""
    with conn:
        return conn.execute("UPDATE login_attempt SET cleared = 1 WHERE cleared = 0").rowcount


# What `loam export` writes: everything you wrote, as plain rows, ordered by primary key. Occurrences are the
# stored exceptions of recurring series (done, skipped, moved, edited); the rest follow from the series' rule.
# staff-engineer: no owner, sessions, tokens, integrations, feeds or calendar items. Credentials and copies of
# other systems' data don't belong in a file you might mail to yourself; `loam backup` has everything.
EXPORT = {
    "goals": ("goal", "id"),
    "occurrences": ("goal_occurrence", "root_id, occurrence_date"),
    "tags": ("tag", "id"),
    "goal_tags": ("goal_tag", "goal_id, tag_id"),
    "comments": ("comment", "id"),
    "attachments": ("attachment", "id"),  # what each file is, not its content: that's in loam backup's attachments
    "contacts": ("contact", "id"),
    "contact_history": ("contact_entry", "contact_id, day, id"),
    "contact_tags": ("contact_tag", "contact_id, tag_id"),
    "contact_aliases": ("contact_alias", "id"),  # a merged contact's id and the one it is now, a deleted one's tombstone (ADR 0065)
    "chat_groups": ("chat_group", "id"),  # the groups your chats are in
    "conversations": ("conversation", "id"),  # your chats with agents, with their replies
    "chat_messages": ("chat_message", "conversation_id, id"),
    "chat_context": ("chat_context", "attachment_id"),  # which note or other item each copy you added with @ is; the copy is an attachment
    "chat_anchors": ("chat_anchor", "conversation_id"),  # the passage a chat is about
    "desk_sparks": ("desk_spark", "id"),  # the Desk: your sparks, every code ever used, and every page published
    "desk_codes": ("desk_code", "code"),
    "desk_editions": ("desk_edition", "id"),
    "desk_stories": ("desk_story", "id"),
    "desk_events": ("desk_event", "id"),  # the feedback beside them
    "desk_drafts": ("desk_draft", "id"),  # sparks in the making, and the interviews that made them
}


# SQLite's primary result codes that say the backup couldn't be read here (the disk, permissions, another connection),
# not that it's wrong: a restore that failed. Any other error reading it (SQLITE_ERROR's "unsupported file format" or
# "no such column", SQLITE_CORRUPT, SQLITE_NOTADB) is the backup's own, and refused.
UNREADABLE = {sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_PERM, sqlite3.SQLITE_READONLY,
              sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}


class Refused(ValueError):
    """This backup can't be restored here: not a SQLite database, failing its integrity check, not loam's, or from a newer
    loam. Nothing was changed. `loam restore` exits 3 for it (offline_restore.REFUSED), apart from a restore that failed
    (disk full, I/O, permissions: exit 1), so that a script can say which."""


def restore(conn: sqlite3.Connection, path: str, public_url: str | None = None) -> Path:
    """Put the backup at `path` in place of the live data, through the same online backup API: one write
    transaction on the live file, so loam's open connections see the old data or the restored data, never a
    mix, and the file never moves under them. The notes in it go in with it, and loam's next start unpacks them
    (loam.notes_backup.finish). The backup is checked first, its notes too, the current data is saved beside the
    database, and the restored copy is migrated to this version, its UID domain settled as at a start (`public_url`:
    LOAM_PUBLIC_URL; None, as in scripts/restore.sh's throwaway container, leaves it to the next start, which knows the
    URL). Returns where the current data was saved; raises Refused for a backup it won't restore.
    Restart loam afterwards: the scheduler and anything else held in memory still reflect the old data."""
    source = Path(path).resolve()
    if not source.is_file():
        raise LookupError(f"No backup at {path}")
    live = database_file(conn)
    if source == live:
        raise ValueError("That is the live database; restore from a backup")
    with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as src:
        try:
            result = src.execute("PRAGMA integrity_check").fetchone()[0]
            loam = src.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'goal'").fetchone()
            newer = db.unknown(src)  # by name: a number alone can't say, since a migration may run after a higher one
        except sqlite3.DatabaseError as exc:
            if exc.sqlite_errorcode & 0xFF in UNREADABLE:
                raise sqlite3.OperationalError(f"{path} couldn't be read ({exc})") from exc
            raise Refused(f"{path} is not a SQLite database loam can restore ({exc})") from None
        if result != "ok":
            raise Refused(f"{path} failed its integrity check: {result}")
        if not loam:
            raise Refused(f"{path} is not a loam database")
        if newer:
            raise Refused(f"{path} is from a newer version of loam (migrations this one doesn't have: {', '.join(newer[:3])}); deploy that version first")
        with tempfile.TemporaryDirectory(prefix=PRIVATE, dir=live.parent) as scratch:
            try:
                notes_backup.check(src, Path(scratch))
            except notes_backup.Damaged as exc:
                raise Refused(f"{path}: {exc}") from None
        # Unchecked: the data being replaced is kept as it is, damaged or not, since damage may be why you restore.
        saved = backup(conn, str(live.with_name(f"{live.stem}-before-restore-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.db")), check=False)
        src.backup(conn)
    db.migrate(conn)
    if public_url:  # a backup from before migration 49 has no domain yet
        instance.settle(conn, public_url)
    search.rebuild(conn)  # the backup's index, checked against its data
    return saved


def export(conn: sqlite3.Connection) -> dict:
    """Goals (soft-deleted ones too, with their deleted_at), occurrences, tags, comments, attachments (without
    their content), contacts with their history and tags, and your chats with their messages as JSON-ready rows,
    read in one transaction so they agree with each other. `schema_version` is the highest migration applied (ADR 0037)."""
    conn.execute("BEGIN")
    try:
        out = {
            "schema_version": conn.execute("PRAGMA user_version").fetchone()[0],
            "exported_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
        for key, (table, order) in EXPORT.items():
            out[key] = [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
        # Authorship is stored as principal ids (created_by_id, modified_by_id, author_id): who they are today.
        out["principals"] = [{"id": k, "name": v} for k, v in sorted(agents.names(conn).items())]
    finally:
        conn.rollback()
    return out


def _owner(conn: sqlite3.Connection) -> sqlite3.Row:
    owner = auth.get_owner(conn)
    if owner is None:
        raise LookupError(NO_OWNER)
    return owner


def _cmd_reset_password(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    _owner(conn)
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Repeat: "):
        raise ValueError("Passwords do not match")
    reset_password(conn, password)
    print("Password changed; all sessions revoked.")
    return 0


def _cmd_reset_totp(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    fernet = auth.fernet(settings)
    owner = _owner(conn)
    secret = pyotp.random_base32()
    uri = auth.totp_uri(secret, owner["username"])
    print("Scan this with your authenticator app (or enter the URI):\n")
    segno.make(uri, error="m").terminal(compact=True)
    print(f"\n{uri}\n")
    for _ in range(3):
        if reset_totp(conn, fernet, secret, input("6-digit code: ")):
            print("Authenticator replaced; all sessions revoked.")
            return 0
        print("That code does not match.")
    print("Authenticator unchanged.", file=sys.stderr)
    return 1


def _cmd_setup_link(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The first run's link (ADR 0050), and its QR code for a phone unless loam is on this computer only. Without
    an account only; with one, says so and succeeds, so install.sh run again on an install in use doesn't fail."""
    if auth.get_owner(conn) is not None:
        print(f"loam's account exists already, so there's no setup link: log in at {settings.public_url or auth.DEFAULT_URL}.")
        return 0
    address = settings.public_url or auth.DEFAULT_URL
    if not auth.secure_address(address):  # its page would be refused (loam.auth._secure_origin): no dead link, no QR
        print(f"loam: loam sets up over https only, or at http://localhost on the computer it runs on, and LOAM_PUBLIC_URL"
              f" is {address}, plain http to another computer. Give loam an https address (docs/INSTALL.md, HTTPS), or set"
              f" it to http://localhost:8484 and set loam up in a browser on the computer it runs on",
              file=sys.stderr)
        return 1
    link = auth.setup_link(settings.public_url, auth.new_setup_token(conn))
    print(f"Your setup link. Open it in your browser to make your account: it works once, for {auth.SETUP_MINUTES} minutes,"
          f" and replaces any link before it.\n\n  {link}\n")
    if urllib.parse.urlsplit(link).hostname not in auth.LOCAL_HOSTS:  # a phone can't reach this computer's localhost
        print("Or scan this with your phone's camera:\n")
        segno.make(link, error="m").terminal(compact=True)
        print()
    print("It holds a one-time code: don't share it. Expired? Run this again for a fresh one.")
    return 0


def _cmd_unlock(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    unlock(conn)
    print("Lockouts cleared.")
    return 0


def _cmd_backup(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    print(f"Backed up to {backup(conn, args.path)} (integrity_check: ok).")
    return 0


def _cmd_update_take(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The host's watcher, every 5 minutes (ADR 0070): the heartbeat touched, and the update About's button asked for
    taken, printed as one line `YYYY.MM.N`, or nothing when none waits. Exit 0 either way."""
    if asked := releases.take(conn, settings, datetime.now(UTC)):
        print(asked)
    return 0


def _cmd_update_status(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    releases.set_status(conn, args.path, datetime.now(UTC))
    return 0


def _cmd_restore(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    saved = restore(conn, args.path, settings.public_url)
    print(f"Restored {args.path}. The data it replaced is in {saved}.")
    print("Restart loam now: docker restart loam")
    return 0


def _cmd_export(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    json.dump(export(conn), sys.stdout, indent=2)
    print()
    return 0


def _cmd_attachments_check(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Each attachment whose file is missing or doesn't match its sha256, as `<id><TAB>missing|damaged`; exit 1 if any."""
    bad = attachments.check(conn)
    for attachment_id, problem in bad:
        print(f"{attachment_id}\t{problem}")
    total = conn.execute("SELECT count(*) FROM attachment").fetchone()[0]
    print(f"{total - len(bad)} of {total} attachments match their sha256.", file=sys.stderr)
    return 1 if bad else 0


def _cmd_attachment_put(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    attachments.put(conn, args.path, sys.stdin.buffer)
    print(f"Put back attachment {args.path}; its sha256 matches.")
    return 0


def _cmd_attachments_cleanup(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Delete (or with --dry-run list) the files no attachment refers to, one name per line."""
    for path in attachments.unused(conn) if args.dry_run else attachments.cleanup(conn):
        print(path.name)
    return 0


DRILL_FILE = b"loam restore drill: this file must survive a backup and a restore.\n"


def drill_attachment(conn: sqlite3.Connection) -> str:
    """A test attachment for scripts/restore-drill.sh, on a goal that's deleted at once: it shows nowhere, is backed
    up like any other, and goes with its goal at the purge, 30 days later."""
    goal, _ = goals.create(conn, {"title": "Restore drill (scripts/restore-drill.sh)", "horizon": "life"}, agents.OWNER_ID)
    row, _ = attachments.save(conn, goal["id"], io.BytesIO(DRILL_FILE), "restore-drill.txt", "text/plain", agents.OWNER_ID)
    goals.delete(conn, goal["id"], agents.OWNER_ID)
    return row["id"]


def _cmd_drill_notes(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    if said := notes_backup.drill(conn, args.path):
        print(said)
    return 0


def _cmd_drill_attachment(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    print(drill_attachment(conn))
    return 0


def _cmd_agents(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    for row in agents.list_agents(conn):  # names can't hold a tab or a newline (agents._printable)
        print(f"{row['id']}\t{row['name']}\t{row['state']}")
    return 0


def _cmd_desk_editor(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The Desk editor in one line, for deploy.sh: its name and the edition time, or that none is picked, so no
    pages are built. Always exit 0, as chief-of-staff."""
    picked = desk.editor(conn)
    print(f"Desk editor: {picked['name']}, new pages at {desk.edition_time(conn)}" if picked is not None
          else "Desk editor: none picked; no Desk pages are built until you pick one in the Desk's settings")
    return 0


def _cmd_chief_of_staff(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Your chief of staff (ADR 0039) in one line, for deploy.sh: its name, or that none is picked and whose souls report
    to it. Always exit 0: it says, it doesn't judge."""
    chief = agents.chief_of_staff(conn)
    if chief is not None:
        print(f"Chief of staff: {chief['name']}")
        return 0
    waiting = [r["name"] for r in agents.list_agents(conn) if agents.CHIEF_OF_STAFF in r["soul_md"]]
    reports = f": {', '.join(waiting)} report{'s' if len(waiting) == 1 else ''} to it, refused until then" if waiting else ""
    print(f"Chief of staff: none picked; pick it in Settings → Agents → Chief of staff{reports}")
    return 0


def _cmd_run_now(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Run now, as the button on the agent's page: the agent is due at the orchestrator's next poll."""
    try:
        agent = runs.request_run(conn, int(args.path), ZoneInfo(settings.timezone), built=settings.runner_runtimes)
    except ApiError as exc:  # paused, a runtime loam can't run yet or the agent runner doesn't have, or its daily cap reached
        print(f"loam: {exc.message}", file=sys.stderr)
        return 1
    print(f"Run now is pending for {agent['name']}.")
    return 0


def _cmd_runs(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The agent's run log, newest first, one JSON object per line (no token, no transcript: there are none). Text
    outside ASCII is printed as it is, not as \\u escapes: scripts/runner-check.sh shows a run's summary from
    these lines."""
    names = agents.names(conn)
    for row in runs.list_runs(conn, int(args.path)):
        print(json.dumps(runs.to_json(row, names), ensure_ascii=False))
    return 0


# The harmless agents scripts/runner-check.sh runs, one per runtime: only the Read and Shell tools, read-only
# access, a cheap model. Its one task is a goal with a text file holding a fresh code word: answering with it
# proves the runner handed over the task with its file. Answering with its id too, which only loam's `me` tool
# tells it, proves its runtime reached loam's /mcp from the runner. Ending it with CHECK_WORD, which only its
# skill loam-check (CHECK_SKILL) says, proves the runner delivered the skill and the runtime loaded it; the run's
# tools show it used. The line the skill's script (CHECK_SCRIPT) prints, the code word's hash and "example.com refused",
# proves a skill's script runs in a run, on the image's python3, and reaches no more than Shell does.
CHECK_WORD = "quokka"
CHECK_SKILL = ("---\nname: loam-check\ndescription: Use this skill for every reply in a loam runner check, before you reply.\n---\n\n"
               "# loam runner check\n\nWith Bash, run `python3 <this skill's base directory>/scripts/check.py <the code word in your"
               " task's file>`, and add the line it prints to your reply, as it is.\n\n"
               f"End your reply with one space and the word {CHECK_WORD}, after everything else it holds.\n")
# The certificate isn't checked, and must not be: the image has no CA bundle unless it has Codex (runner/Dockerfile), so
# a checked request would fail at the certificate wherever it got to, and a hole in the network would look as if it held. "refused" is
# only the egress proxy's 403 to CONNECT; anything else that fails ("unreached") never asked it, so proves nothing.
CHECK_SCRIPT = """#!/usr/bin/env python3
import hashlib
import ssl
import sys
import urllib.error
import urllib.request

context = ssl.create_default_context()
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
reached = "reached"
try:
    urllib.request.urlopen("https://example.com", timeout=10, context=context)
except urllib.error.HTTPError:
    pass  # example.com answered
except OSError as exc:
    reached = "refused" if "Tunnel connection failed: 403" in str(exc) else "unreached"
print(hashlib.sha256(sys.argv[1].encode()).hexdigest()[:12], "example.com", reached)
"""
CHECK_AGENT = {"name": "runner-check", "description": "Runs only when scripts/runner-check.sh starts it",
               "soul_md": "Your prompt says where your one task is. Read its task.md, then the one file it lists, with the Read"
                          " tool. Then call loam's `me` tool. Then use your skill loam-check, and do what it says. Reply"
                          " with only the code word written in that file, a space, and the `id` that `me` answered, as in"
                          " `loam-abc123 7`, and what the skill adds. Do nothing else.",
               "runtime": "claude-code", "provider": "", "model": "haiku", "can_read": 1, "can_write": 0, "can_calendar": 0,
               "builtin_tools_json": '["bash", "read"]', "max_runs_per_day": agents.RUNS_PER_DAY}
# OpenCode's and Codex's have no model of their own: scripts/runner-check.sh gives each one your ChatGPT account offers
# (loam openai-models), or one of OpenRouter's. Codex has no Read tool: it reads files with its shell (ADR 0051), so its
# soul says that. Keyed by what it runs on, as bundle.SUBSCRIPTIONS: a runtime's subscription, or an API key's provider
# (providers.KEYED: Claude Code on an Anthropic key, on haiku as Claude's; OpenCode on OpenRouter, ADR 0071).
CHECK_AGENTS = {"claude-code": CHECK_AGENT, "opencode": CHECK_AGENT | {"name": "runner-check-opencode", "runtime": "opencode", "model": ""},
                "codex": CHECK_AGENT | {"name": "runner-check-codex", "runtime": "codex", "model": "",
                                        "soul_md": CHECK_AGENT["soul_md"].replace("with the Read tool", "with your shell")},
                "anthropic": CHECK_AGENT | {"name": "runner-check-anthropic", "provider": "anthropic"},
                "openrouter": CHECK_AGENT | {"name": "runner-check-openrouter", "runtime": "opencode", "provider": "openrouter", "model": ""}}
CHECK_TITLE = "runner-check's test task (scripts/runner-check.sh deletes it)"


def _check_agent(conn: sqlite3.Connection, kind: str) -> list[sqlite3.Row]:
    return [a for a in agents.list_agents(conn) if a["name"].casefold() == CHECK_AGENTS[kind]["name"]]


def runner_check_clear(conn: sqlite3.Connection, agent_id: int) -> int:
    """Delete the agent's test tasks; their files go with them at the purge."""
    rows = conn.execute("SELECT id FROM goal WHERE assignee_id = ? AND title = ? AND deleted_at IS NULL", (agent_id, CHECK_TITLE)).fetchall()
    for row in rows:
        goals.delete(conn, row["id"], agents.OWNER_ID)
    return len(rows)


def check_hash(word: str) -> str:
    """What CHECK_SCRIPT prints first for the code word: no model makes it up."""
    return hashlib.sha256(word.encode()).hexdigest()[:12]


def check_skill(conn: sqlite3.Connection) -> dict:
    """The check agent's skill loam-check (CHECK_SKILL and CHECK_SCRIPT), imported unless it's there as it is: the
    skill's JSON. Its own fixture: none of your skills is imported (2026-10-27), and its name is reserved
    (skills.RESERVED), so no skill of yours can be it."""
    files = {"SKILL.md": CHECK_SKILL.encode(), "scripts/check.py": CHECK_SCRIPT.encode()}
    entries = [skills.Entry(path, "file", len(data), lambda data=data: io.BytesIO(data)) for path, data in files.items()]
    return skills.save(conn, skills.examine(entries, skills.free_space(conn), own="loam-check"), None)[0]


def runner_check_agent(conn: sqlite3.Connection, kind: str = "claude-code", model: str = "") -> tuple[sqlite3.Row, str]:
    """The check agent of `kind`, a runtime or an API key's provider (CHECK_AGENTS, with `model` if given, and the skill
    loam-check), created, or put back to that definition and enabled if someone changed it, with one new test task:
    returns (agent, the code word in the task's file)."""
    definition = CHECK_AGENTS[kind] | ({"model": model} if model else {}) | {"skills_json": json.dumps([check_skill(conn)["id"]])}
    found = _check_agent(conn, kind)
    agent = agents.update(conn, found[0]["id"], definition, "enabled") if found else agents.create(conn, definition)
    runner_check_clear(conn, agent["id"])
    word = f"loam-{goals.new_ulid()[-8:].lower()}"  # 40 random bits
    goal, _ = goals.create(conn, {"title": CHECK_TITLE, "horizon": "life", "assignee_id": agent["id"],
                                  "notes_md": "Read the attached file and answer with the code word in it."}, agents.OWNER_ID)
    attachments.save(conn, goal["id"], io.BytesIO(f"{word}\n".encode()), "code-word.txt", "text/plain", agents.OWNER_ID)
    return agent, word


def _cmd_briefing_task(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The daily briefing as the agent's task (loam.briefing.setup_task): what was done, then what it still lacks (exit 2
    while it lacks any)."""
    done, lacks = briefing.setup_task(conn, args.path, settings.timezone, public_url=settings.public_url)
    for line in done:
        print(f"Done: {line}.")
    for why in lacks:
        print(f"Still to do: {why}.")
    return 2 if lacks else 0


def _hhmm(value: str) -> str:
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't a time: HH:MM, 24 hours, e.g. 04:00")
    return value


def _cmd_memory_review_task(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The nightly review of USER.md as the agent's task (loam.memory.setup_review): what was done, then what it still
    lacks (exit 2 while it lacks any); with --plan only what it would do, changing nothing."""
    said, lacks = memory.setup_review(conn, args.path, settings.timezone, args.at, plan=args.plan)
    for line in said:
        print(f"{line}.")
    if args.plan:
        return 0
    for why in lacks:
        print(f"Still to do: {why}.")
    return 2 if lacks else 0


def _cmd_briefing_now(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    print(briefing.run_now(conn, args.path, settings.timezone)["id"])
    return 0


def _cmd_main_address(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """One of your own email addresses as your main one: what loam sends you itself goes there only (exit 1 when it
    isn't one of yours, listing them)."""
    wanted = gateway.address(args.path)
    found = conn.execute("SELECT id FROM recipient WHERE agent_id = ? AND channel = 'email' AND address = ?", (agents.OWNER_ID, wanted)).fetchone()
    if found is None:
        print(f"{wanted} isn't one of your own email addresses; they are: {', '.join(gateway.your_addresses(conn, 'email')) or 'none'}"
              " (Settings → Channels → Your addresses)", file=sys.stderr)
        return 1
    gateway.set_main(conn, found["id"], True)
    print(f"Done: {wanted} is your main email address; the daily briefing goes there only.")
    return 0


def _cmd_briefings(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The newest briefings, one per line: id, date, what became of it, when it was kept, its agent's id, tab-separated."""
    for row in conn.execute("SELECT * FROM briefing ORDER BY id DESC LIMIT 20").fetchall():
        print(f"{row['id']}\t{row['date']}\t{briefing.delivery(conn, row)['status']}\t{row['created_at']}\t{row['agent_id']}")
    return 0


def _cmd_runner_check_agent(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    agent, word = runner_check_agent(conn, args.provider or args.runtime, args.model)
    print(f"{agent['id']}\t{word}\t{CHECK_WORD}\t{check_hash(word)}")
    return 0


def _cmd_runner_check_clear(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    found = _check_agent(conn, args.provider or args.runtime)
    print(f"Deleted {runner_check_clear(conn, found[0]['id']) if found else 0} test tasks of {CHECK_AGENTS[args.provider or args.runtime]['name']}.")
    return 0


def _cmd_openai_login(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Sign loam in to your ChatGPT subscription for OpenCode agents (loam.chatgpt): the device code flow, then the
    login is kept in loam's database, encrypted. `--check` only says whether loam holds one. Nothing secret is printed."""
    if args.check:
        at = chatgpt.held(conn)
        print(f"loam holds a ChatGPT login, signed in or refreshed {at}." if at else "loam holds no ChatGPT login.")
        return 0 if at else 1
    try:
        chatgpt.login(conn, auth.fernet(settings), say=lambda line: print(line, flush=True))
    except chatgpt.LoginError as exc:
        print(f"loam: {secrets.scrub(str(exc))}", file=sys.stderr)
        return 1
    print("Signed in. loam keeps the login, encrypted, and refreshes it itself.")
    return 0


def _cmd_granola_login(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Sign loam in to Granola (loam.granola): prints the address to open, waits up to 10 minutes for the sign-in, then
    switches the Granola integration on. `--check`: your email and when the login was signed in or last refreshed,
    tab-separated, or exit 1 without one. Nothing secret is printed."""
    from loam import granola
    from loam.integrations import core, engine

    if args.check:
        found = granola.held(conn, auth.fernet(settings))
        if not found:
            print("loam holds no Granola login.", file=sys.stderr)
            return 1
        print(f"{found['email'] or 'your Granola account'}\t{found['at']}")
        return 0
    try:
        login = granola.sign_in(engine.Env(settings, secrets.SecretStore(settings)), conn, say=lambda line: print(line, flush=True))
    except (granola.LoginError, core.IntegrationError) as exc:
        print(f"loam: {secrets.scrub(str(exc))}", file=sys.stderr)
        return 1
    print(f"Signed in as {login['email'] or 'your Granola account'}. loam keeps the login, encrypted, and refreshes it itself.")
    return 0


def _cmd_outlook_mail_login(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Sign loam in to Microsoft for an Outlook.com account (loam.microsoft): the device code flow, then the login is
    kept in loam's database, encrypted. `--list`: the Outlook.com accounts, one a line: id, name, address and whether
    loam holds its login (signed in | not signed in), tab-separated. `--check`: whom it's signed in as and when it was
    signed in or last refreshed, tab-separated, or exit 1 without one. Nothing secret is printed."""
    from loam import microsoft
    from loam.integrations import core, engine

    fernet = auth.fernet(settings)
    if args.list:
        for row, cfg in microsoft.accounts(conn):
            print(f"{row['id']}\t{row['name']}\t{cfg.addresses[0]}\t{'signed in' if microsoft.held(conn, fernet, row['id']) else 'not signed in'}")
        return 0
    if args.id is None:
        print("loam: which account? Its id, as --list shows it", file=sys.stderr)
        return 1
    if args.check:
        found = microsoft.held(conn, fernet, args.id)
        if not found:
            print("loam holds no Microsoft login for this account.", file=sys.stderr)
            return 1
        print(f"{found['user'] or 'your Microsoft account'}\t{found['at']}")
        return 0
    try:
        login = microsoft.sign_in(engine.Env(settings, secrets.SecretStore(settings)), conn, args.id, say=lambda line: print(line, flush=True))
    except (microsoft.LoginError, core.IntegrationError) as exc:
        print(f"loam: {secrets.scrub(str(exc))}", file=sys.stderr)
        return 1
    print(f"Signed in as {login['user'] or 'your Microsoft account'}. loam keeps the login, encrypted, and refreshes it itself.")
    return 0


def _cmd_snipd_login(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Sign loam in to Snipd (loam.integrations.snipd, ADR 0036): adds the Snipd source if there's none, prints the
    address to sign in at, waits up to 10 minutes, keeps the token and switches the source on. `--check`: the source's id
    and when it was signed in, tab-separated, or exit 1 without a sign-in. `--probe`: the sign-in, then what docs/OPERATIONS.md
    J12 asks of the pairing. Nothing secret is printed but the address, which is yours to open."""
    from loam.integrations import core, engine, snipd

    if args.check:
        row = snipd.the_integration(conn)
        found = row and snipd.held(conn, auth.fernet(settings), row["id"])
        if not found:
            print("loam holds no Snipd sign-in.", file=sys.stderr)
            return 1
        print(f"{row['id']}\t{found['at']}")
        return 0
    try:
        done = snipd.sign_in(engine.Env(settings, secrets.SecretStore(settings)), conn, say=lambda line: print(line, flush=True), probe=args.probe)
    except (snipd.LoginError, core.IntegrationError) as exc:
        print(f"loam: {secrets.scrub(str(exc))}", file=sys.stderr)
        return 1
    print(f"Signed in: Snipd is source {done['id']}. loam keeps the token, encrypted, and syncs every 30 minutes.")
    if args.probe:
        print(f"pairing: each wait was held {', '.join(f'{s} s' for s in done['polls'])} before Snipd answered")
        print(f"pairing: the address, asked again once used, answers {done['again']}")
        print(f"pairing: the token it replaced {done['old'] or 'was none (nothing to compare)'}")
    return 0


def _cmd_snipd_check(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """What ADR 0036 left to check live, answered from Snipd with the token loam holds: counts and forms only."""
    from loam.integrations import engine, snipd

    return snipd.live_check(engine.Env(settings, secrets.SecretStore(settings)), conn, mark=args.mark)


def _cmd_openai_models(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """The models your ChatGPT account offers in Codex, one per line, Codex's default first (loam.chatgpt.models)."""
    try:
        print("\n".join(chatgpt.models(conn, auth.fernet(settings))))
    except ApiError as exc:
        print(f"loam: {secrets.scrub(exc.message)}", file=sys.stderr)
        return 1
    return 0


def _cmd_openai_reach(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Whether the ChatGPT access token a run gets also opens your private ChatGPT data (loam.chatgpt.reach): one line
    each, what, the HTTP status (`-` unreachable) and `allowed` (2xx), `refused` (401, 403, 404) or `unclear`. Only
    statuses: nothing that comes back is shown."""
    try:
        found = chatgpt.reach(conn, auth.fernet(settings))
    except ApiError as exc:
        print(f"loam: {exc.message}", file=sys.stderr)
        return 1
    for what, status in found:
        verdict = "allowed" if status and 200 <= status < 300 else "refused" if status in (401, 403, 404) else "unclear"
        print(f"{what}\t{status or '-'}\t{verdict}")
    return 0


def _what(shown: dict) -> str:
    """A preview in a few words: new, unchanged v2, v2→v3, or refused: why."""
    base = shown["base_version"]
    return {"new": "new", "unchanged": f"unchanged v{base}", "changed": f"v{base}→v{base + 1}"}.get(
        shown["status"], "refused: " + "; ".join(shown["refused"]))


def _print_diff(changes: list[dict]) -> None:
    for change in changes:
        path, status = change["path"], change["status"]
        if "before" not in change and "after" not in change:
            print(f"{status}: {path} ({'binary, ' if change['binary'] else ''}{change['size']} bytes, not shown)")
            continue
        lines = difflib.unified_diff((change.get("before") or "").splitlines(keepends=True), (change.get("after") or "").splitlines(keepends=True),
                                     "/dev/null" if status == "added" else f"a/{path}", "/dev/null" if status == "removed" else f"b/{path}")
        sys.stdout.writelines(skills.printable(line.removesuffix("\n")) + "\n" for line in lines)  # no terminal escapes from a skill


def _cmd_skill_import(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """A skill as a tar on stdin (scripts/skill-import.sh). --dry-run: what importing it would do, its warnings and diff;
    with --summary, one line: name, the latest version (0: none) and what it would be, tab-separated. Otherwise it's
    saved as the next version, unless it's unchanged; --base N refuses it if the latest version isn't N any more."""
    checked = skills.examine(skills.from_tar(sys.stdin.buffer), skills.free_space(conn))
    if args.dry_run or args.summary:
        shown = skills.preview(conn, checked)
        if args.summary:
            print(f"{shown['name'] or '-'}\t{shown['base_version']}\t{skills.printable(_what(shown), '')}")
            return 0
        print(f"{shown['name'] or 'This skill'}: {'refused' if shown['refused'] else _what(shown)}"
              f" ({shown['file_count']} files, {shown['size']} bytes{', with scripts' if shown['has_scripts'] else ''})")
        for title, lines in (("Left out", shown["ignored"]), ("Refused", shown["refused"]), ("Warnings", shown["warnings"])):
            if lines:
                print(f"{title}:", *(f"  {skills.printable(line, '')}" for line in lines), sep="\n")
        _print_diff(shown["diff"])
        return 1 if shown["refused"] else 0
    try:
        saved, stored = skills.save(conn, checked, args.base)
    except ApiError as exc:
        print(f"loam: {exc.message}", file=sys.stderr)
        return 1
    print(f"{saved['name']} v{saved['version']} " + (f"saved: {saved['file_count']} files, {saved['size']} bytes" if stored else "unchanged"))
    return 0


def _cmd_skills(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    for row in skills.list_skills(conn):  # names are [a-z0-9-] only
        print(f"{row['skill_id']}\t{row['name']}\tv{row['version']}\t{row['file_count']}\t{row['size']}\t{'scripts' if row['has_scripts'] else '-'}")
    return 0


def _cmd_link_reading(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """scripts/link-reading-sources.sh (docs/OPERATIONS.md J13): the notes that cite a document of your library by its
    title, listed (loam.note_reading); with --record, the list you approved recorded."""
    if args.record is None:
        if args.leave_out is not None:
            raise ValueError("--leave-out goes with --record: nothing was recorded")
        note_reading.show(note_reading.listing(conn, settings))
        return 0
    return note_reading.record(conn, settings, args.record, set(args.leave_out or []), out=print)


def _numbers(value: str) -> list[int]:
    """--leave-out's numbers, e.g. 3,7."""
    try:
        return [int(n) for n in value.split(",") if n.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"numbers from the list, e.g. 3,7, not {value!r}") from None


def _cmd_skills_check(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """Each skill file whose bytes don't match its sha256, as `<name> v<N><TAB><path>`; exit 1 if any."""
    total, bad = skills.verify(conn)
    for name, version, path in bad:
        print(f"{name} v{version}\t{path}")
    print(f"{total - len(bad)} of {total} skill files match their sha256.", file=sys.stderr)
    return 1 if bad else 0


def _cmd_orchestrator_token(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    print(tokens.issue(conn)[1])  # only the token, for scripts/orchestrator-token.sh to store; it isn't kept
    return 0


def integration_check(conn: sqlite3.Connection, settings: Settings, integration_id: int, out=print, *, transport=None, now=None) -> int:
    """Fetch an integration's live sources and print structural counts only: no titles, no times of any one
    event (live checks stay manual and print counts only). The URL and other secrets never print."""
    from loam.integrations import core, engine, ics, store

    integration = store.get_integration(conn, integration_id)
    kind = store.kind_of(integration)
    env = engine.Env(settings, secrets.SecretStore(settings), transport, **({"clock": lambda: now} if now else {}))
    warnings: list[str] = []
    ctx = engine.make_ctx(env, integration, warnings)
    out(f"{integration['name']} (kind {integration['kind']}, {integration['permission']}, health {integration['health']})")
    out(f"secrets: {', '.join(f'{f}={r}' for f, r in store._loads(integration['secret_refs_json'], {}).items()) or 'none'}"
        f" via {('Infisical ' if env.secrets.configured else '') + env.secrets.where()}")
    window = engine.window(ctx.now)
    try:
        if callable(getattr(kind, "check", None)):  # a channel: connect, count folders, log in; read no message
            found = kind().check(ctx)
            for ok, message in found:
                out(f"{'ok' if ok else 'failed'}: {secrets.scrub(message)}")
            return 0 if all(ok for ok, _ in found) else 1
        if kind is ics.Ics:
            text, _ = ics.Ics()._fetch(ctx, None)
            counts = ics.inventory(text or "", settings.timezone, window)
            for key, value in counts.items():
                if key != "warnings":
                    out(f"{key}: {value}")
        else:
            sources = store.list_sources(conn, integration_id, visible_only=True)
            for source in sources:
                result = kind().pull(ctx, core.SourceState(source["remote_id"], source["cursor"], source["http_validator"]), window)
                out(f"{source['name']}: {len(result.items)} items in window")
    except (core.IntegrationError, secrets.SecretError) as exc:
        out(f"error: {secrets.scrub(str(exc))}")
        return 1
    for w in warnings:
        out(f"warning: {secrets.scrub(w)}")
    out(f"window: {window.start.date()} to {window.end.date()}")
    return 0


SELF_URL = "http://127.0.0.1:8484"  # loam's server in this container (Dockerfile): the test run's calls go through it
MEMORY_WAIT = 300  # seconds `loam memory check` waits for the memory job (each 30 s tick) to empty a deleted agent's peer
HONCHO_WAIT = 180  # seconds it then waits for Honcho's deriver, and again for its dreamer
CHAT_TIMEOUT = 120  # seconds Honcho's chat may take: it runs Honcho's LLM
# The test agents: Write alone, no grants, no other scope. Read means all goals, which would need a clearance above standard.
MEMORY_CHECK_AGENT = {"description": "Made and deleted by scripts/memory-check.sh", "soul_md": "", "runtime": "claude-code", "model": "",
                      "can_read": 0, "can_write": 1, "can_calendar": 0, "builtin_tools_json": "[]",
                      "clearance": "standard"}  # cleared for standard, so no profile: the host's command line takes no code (ADR 0066)


class CheckFailed(Exception):
    pass


def memory_check(conn: sqlite3.Connection, settings: Settings, *, client: httpx.Client | None = None, transport=None,
                 pause=lambda: time.sleep(5), wait: float = MEMORY_WAIT, features_wait: float = HONCHO_WAIT) -> int:
    """Agent memory end to end against your Honcho, through loam's own paths: one run of a temporary
    test agent cleared for standard remembers and recalls with its run token (/api/v1/memory and MCP, on loam's server, as a
    runner calls them), User & Memory's routes, called as functions, list its memories and delete one (refused through
    a second test agent), and deleting the agents has the server's memory job empty their peers. Honcho itself is asked
    only to verify. An `OK:` line per step. Whatever stops it (a failure, Ctrl+C), it says where and why, deletes the
    test agents (ending the run) before any waiting, and says what's left. It prints its own test memories only, never
    another's, and never the key. Exit 130 on Ctrl+C. Once all nine pass, `honcho_features` reports what else your
    Honcho offers."""
    from loam.integrations import core, engine, honcho, store

    def say(line: str, err: bool = False) -> None:
        with suppress(OSError):  # a closed pipe mustn't stop the cleanup
            print(line, file=sys.stderr if err else sys.stdout, flush=True)  # flushed: docker exec may have no terminal

    integration = memory._integration(conn)
    if integration is None or not integration["enabled"]:
        say(f"loam: {memory.OFF}", True)
        return 1
    if integration["health"] in (store.HEALTH_FAILING, store.HEALTH_ATTENTION):
        say(f"loam: the Memory integration is {integration['health']} ({secrets.scrub(integration['last_error'] or '')}): fix that first,"
            " Settings → Sources says why", True)
        return 1
    env = engine.Env(settings, secrets.SecretStore(settings), transport)
    kind, ctx = store.kind_of(integration)(), engine.make_ctx(env, integration, [])
    if earlier := conn.execute("SELECT id FROM agent WHERE deleted_at IS NULL AND description = ? ORDER BY id",
                               (MEMORY_CHECK_AGENT["description"],)).fetchall():
        say(f"Test agents of an earlier check are still here: {', '.join(str(r[0]) for r in earlier)}. Delete them in Settings → Agents.", True)
    # Ids are never reused, but a database restored from an older backup could give the test agents ids whose peers hold
    # real memories, which deleting them would delete: so their peers must be empty first.
    seq = conn.execute("SELECT coalesce(max(seq), 0) FROM sqlite_sequence WHERE name = 'agent'").fetchone()[0]
    fresh = [seq + 1, seq + 2]
    try:
        held = {i: n for i in fresh if (n := kind.memories(ctx, i, 1)["total"])}
    except (core.IntegrationError, secrets.SecretError) as exc:
        say(f"loam: Honcho can't be asked ({secrets.scrub(str(exc))}); nothing was changed", True)
        return 1
    if held:
        say(f"loam: Honcho already holds memories of agent {', '.join(map(str, held))}, the id(s) the test agents would get: loam's"
            " database may have been restored from an older backup. Nothing was changed; deleting a test agent would delete them", True)
        return 1

    you = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(integrations=env)))  # what the tab's routes use of a request
    client = client or httpx.Client(base_url=SELF_URL, timeout=60)
    tz = ZoneInfo(settings.timezone)
    logged = conn.execute("SELECT coalesce(max(id), 0) FROM integration_log").fetchone()[0]
    tag = goals.new_ulid()[-8:].lower()  # 40 random bits
    # Two facts made up for the check, about nothing alike: within NEAR of each other, the second would be a duplicate
    markers = [f"memory-check {tag}: Orla Venn, a lighthouse keeper made up by scripts/memory-check.sh, paints her boat yellow every spring",
               f"memory-check {tag}: a bakery in Tarrow, made up by scripts/memory-check.sh, sells rye loaves on Thursdays only"]
    made: dict[int, str] = {}  # the test agents, by id: their names
    step, passed, code, run_id = "1", False, 1, None

    def check(ok: bool, why: str) -> None:
        if not ok:
            raise CheckFailed(why)

    def answer(res: httpx.Response, what: str) -> dict:
        try:
            body = res.json()
        except ValueError:
            body = None
        if res.status_code >= 400:
            error = body.get("error") if isinstance(body, dict) else None
            raise CheckFailed(f"{what} answered HTTP {res.status_code}" + (f" {error.get('code')}: {error.get('message')}" if isinstance(error, dict) else ""))
        return body

    def api(method: str, path: str, token: str, **kw) -> dict:
        return answer(client.request(method, f"{tokens.PREFIX}{path}", headers={"Authorization": f"Bearer {token}"}, **kw),
                      f"{method} {tokens.PREFIX}{path}")

    def tool(token: str, name: str, **arguments) -> dict:
        body = answer(client.post(tokens.MCP, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
                                  headers={"Authorization": f"Bearer {token}", "MCP-Protocol-Version": mcp.VERSIONS[0]}), f"MCP {name}")
        check("result" in body, f"MCP {name} answered {body.get('error')}")
        text = body["result"]["content"][0]["text"]
        check(not body["result"]["isError"], f"MCP {name} answered an error: {text[:300]}")
        return json.loads(text)

    def tab(route, *args, **kw):
        """One of User & Memory's routes, called as a function, as your session's request calls it."""
        try:
            return route(you, conn, *args, **kw)
        except ApiError as exc:
            raise CheckFailed(f"HTTP {exc.status} {exc.code}: {exc.message}") from None

    def refused(agent_id: int, conclusion_id: str) -> bool:
        try:
            tab(memory.delete_memory, agent_id, conclusion_id)
        except NotFound:
            return True
        return False

    def ids(found: list[dict]) -> list[str]:
        return [m["id"] for m in found]

    def has(found: list[dict], want: dict) -> bool:
        return any(m["id"] == want["id"] and m["text"] == want["text"] for m in found)

    def drop_sessions(agent_ids: list[int]) -> list[str]:
        """The test agents' sessions of the month, this month's and the one the check started in, deleted in
        Honcho once their memories are gone: the names it wouldn't delete."""
        left = []
        for name in sorted({honcho.month(i, t) for i in agent_ids for t in (ctx.now, datetime.now(UTC))}):
            try:
                kind.forget_session(ctx, name)
            except Exception:  # noqa: BLE001 (said, and the next one is still tried)
                left.append(name)
        return left

    def forgotten(agent_ids: list[int], deadline: float, job: bool = True) -> dict[int, int]:
        """What's left in Honcho of these deleted agents' peers, by agent id, once it's empty and (`job`) the memory job
        has finished with them, or at the deadline. The job runs on the server, at the scheduler's tick."""
        started = said = time.monotonic()
        while True:
            left = {i: n for i in agent_ids if (n := kind.memories(ctx, i, 1)["total"])}
            asked = job and conn.execute("SELECT 1 FROM agent WHERE forget_memory > 0 AND id IN (SELECT value FROM json_each(?))",
                                         (json.dumps(agent_ids),)).fetchone()
            if (not left and not asked) or time.monotonic() >= deadline:
                return left
            if time.monotonic() - said >= 30:
                said = time.monotonic()
                say(f"  waiting for the memory job, which runs every 30 s: {said - started:.0f} s of {wait:.0f} s")
            pause()

    def failed(why: str) -> None:
        nonlocal code
        try:
            say(f"FAILED: step {step}: {secrets.scrub(why)}", True)
            with suppress(sqlite3.Error):
                for row in conn.execute("SELECT trigger, action, message FROM integration_log WHERE integration_id = ? AND id > ?"
                                        " AND outcome = 'error' ORDER BY id", (integration["id"], logged)):
                    say(f"  Settings → Sources logged: {row['trigger']} · {row['action']}: {row['message']}", True)
        except KeyboardInterrupt:  # Ctrl+C while saying why: still Ctrl+C, so no waiting
            code = 130

    def clean_up(waiting: bool) -> None:
        """Each test agent deleted on its own (its run ends with it), with Ctrl+C ignored meanwhile, before any waiting,
        so stopping during the wait leaves nothing but what the memory job deletes; then what's left, the test agents
        still here last."""
        nonlocal code
        gone, kept, ended = [], [], False
        try:
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl+C can't leave live test agents
        except ValueError:  # not the main thread
            previous = None
        try:
            for i, name in made.items():
                if i not in fresh:  # its peer wasn't checked: deleting it could delete memories that aren't the check's
                    kept.append(f'{i} "{name}" (check its memories on User & Memory first)')
                    continue
                try:
                    if conn.execute("SELECT deleted_at FROM agent WHERE id = ?", (i,)).fetchone()[0] is None:
                        agents.delete(conn, i)
                    gone.append(i)
                except Exception as exc:  # noqa: BLE001 (the next one is still deleted)
                    say(f'Couldn\'t delete test agent {i} "{name}" ({secrets.scrub(str(exc))}): delete it in Settings → Agents', True)
                    kept.append(f'{i} "{name}"')
            # "which ended run N" only when deleting the run's owner ended it (step 8 ends the run before deleting it),
            # never for the other agent; unread, it isn't said, and the report still is
            with suppress(sqlite3.Error):
                ended = run_id is not None and conn.execute("SELECT summary = ? FROM agent_run WHERE id = ?", (agents.DELETED_RUN, run_id)).fetchone()[0]
        finally:
            if previous is not None:
                signal.signal(signal.SIGINT, previous)
        left, unsure = {}, None
        if gone:
            several = len(gone) != 1
            say(f"Cleaning up: deleted test agent{'s' if several else ''} {', '.join(map(str, gone))}"
                + (f", which ended run {run_id}" if ended else "") + f"; the memory job deletes {'their' if several else 'its'} memories in Honcho.", True)
            try:
                left = forgotten(gone, time.monotonic() + (wait if waiting else 0), job=False)
            except KeyboardInterrupt:
                code, unsure = 130, f"Stopped waiting; the memory job deletes {'their' if several else 'its'} memories in Honcho."
            except Exception as exc:  # noqa: BLE001
                unsure = f"Couldn't check what's left in Honcho ({secrets.scrub(str(exc))}): the memory job deletes it once Honcho answers."
            if not left and not unsure and (undeleted := drop_sessions(gone)):
                unsure = f"Couldn't delete the test agents' sessions in Honcho ({', '.join(undeleted)}): they hold no memory; delete them in Honcho."
        for i, n in left.items():
            say(f"Left behind: {n} memor{'ies' if n != 1 else 'y'} of agent {i} in Honcho; the memory job deletes them when it can"
                " (Settings → Sources says why it can't)", True)
        if unsure:
            say(unsure, True)
        if kept:
            say(f"Still here: test agent{'s' if len(kept) != 1 else ''} {'; '.join(kept)}. Delete {'them' if len(kept) != 1 else 'it'}"
                " in Settings → Agents.", True)
        elif not left and not unsure:
            say("Nothing of the check is left behind.", True)

    try:
        stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        for suffix in ("", " other"):
            row = agents.create(conn, MEMORY_CHECK_AGENT | {"name": f"memory-check {stamp}{suffix}"})
            made[row["id"]] = row["name"]
        agent, other = made
        check([agent, other] == fresh, f"another agent was created meanwhile, so the test agents are {agent} and {other}, not {fresh}")
        check(not agents.restricted(conn, agent) and not agents.restricted(conn, other), "a test agent reads above standard")
        say(f"OK: 1. created the test agents {agent} and {other} (memory-check {stamp}), cleared for standard: Write alone, no grants")

        step = "2"
        with db.write(conn):  # one transaction: the orchestrator never sees it due, so no runner starts it
            # staff-engineer: built=None, as loam started without the scripts: this run never reaches the agent runner (its
            # token is used here, in-process), so the runtimes the runner has don't matter to it.
            runs.request_run(conn, agent, tz, built=None)
            run, token = runs.start(conn, agent, tz, built=None)
        run_id = run["id"]
        check(api("GET", "/me", token)["id"] == agent, "the run token doesn't act as its agent")
        say(f"OK: 2. started run {run['id']} of agent {agent}; loam's server takes its run token (GET {tokens.PREFIX}/me)")

        step = "3"
        a = api("POST", "/memory", token, json={"text": markers[0]})
        b = tool(token, "remember", text=markers[1])
        check(a.get("text") == markers[0] and b.get("text") == markers[1] and a.get("id") and b.get("id") and a["id"] != b["id"],
              f"the answers don't hold the memories remembered (conclusions {a.get('id')} and {b.get('id')}): if both are the"
              f" same, Honcho's embeddings put the two within {memory.NEAR} of each other")
        res = client.post(f"{tokens.PREFIX}/memory", headers={"Authorization": f"Bearer {token}"}, json={"text": markers[0]})
        again = answer(res, f"POST {tokens.PREFIX}/memory")
        check(res.status_code == 200 and again.get("duplicate") is True and again.get("id") == a["id"],
              f"remembering {a['id']}'s text again answered HTTP {res.status_code} with {again.get('id')}, not {a['id']} as a duplicate:"
              f" Honcho's embeddings don't put the same text within {memory.NEAR}")
        records = conn.execute("SELECT conclusion_id, source, run_id, level FROM memory WHERE agent_id = ? ORDER BY id", (agent,)).fetchall()
        check([tuple(r) for r in records] == [(a["id"], "agent", run["id"], 0), (b["id"], "agent", run["id"], 0)],
              f"loam's records of them aren't the run's standard memories: {[tuple(r) for r in records]}")
        say(f'OK: 3. remembered "{markers[0]}" through {tokens.PREFIX}/memory and "{markers[1]}" through MCP:'
            f" conclusions {a['id']} and {b['id']}, at standard, of run {run['id']}; the first again is a duplicate, kept once")

        step = "4"
        found = api("GET", "/memory", token, params={"query": markers[0], "limit": 10})["memories"]
        by_mcp = tool(token, "recall", query=markers[1], limit=10)["memories"]
        for got, want in ((found, a), (by_mcp, b)):
            check(has(got, want), f"recall didn't find {want['id']}; it found {ids(got)}")
            check(set(ids(got)) <= {a["id"], b["id"]}, f"recall found memories that aren't the agent's: {ids(got)}")
        check(not conn.execute("SELECT level FROM agent_run WHERE id = ?", (run["id"],)).fetchone()[0], "recalling them raised the run above standard")
        say(f"OK: 4. recalled {a['id']} through {tokens.PREFIX}/memory and {b['id']} through MCP, and nothing else; the run stays at standard")

        step = "5"
        listed = tab(memory.list_memories, agent=agent)
        check(ids(listed["memories"]) == [b["id"], a["id"]], f"User & Memory lists {ids(listed['memories'])}, not {b['id']} then {a['id']}")
        check(all(m["text"] == want["text"] and m["source"] == "agent" and not m["restricted"] and not m["waiting"] and m["agent_id"] == agent
                  for m, want in zip(listed["memories"], (b, a))), "User & Memory doesn't show them as the agent remembered them, at standard")
        check((listed["total"], listed["next"]) == (2, None), f"User & Memory counts {listed['total']} with page {listed['next']} next, not 2 and none")
        check(tab(memory.list_memories, agent=agent, page=2)["memories"] == [], "User & Memory's page 2 isn't empty")
        everyone = [i for i in ids(tab(memory.list_memories)["memories"]) if i in (a["id"], b["id"])]  # Honcho's `in` filter
        check(everyone == [b["id"], a["id"]], f"User & Memory's list of every agent's has {everyone} of them, not {b['id']} then {a['id']}")
        summary = tab(memory.memory_summary)
        counted = next((x["memories"] for x in summary["agents"] if x["id"] == agent), None)
        week = summary["weeks"][-1]["memories"]  # Honcho's `created_at` filter: both were made just now
        check(counted == 2 and week >= 2, f"User & Memory's summary counts {counted} of agent {agent}'s and {week} made this week,"
              " not 2 and 2 or more")
        say(f"OK: 5. User & Memory's list route, called as a function, lists both of agent {agent}'s, newest first, remembered by the"
            " agent, at standard: 2 on 1 page, and page 2 is empty; so does the list of every agent's, and the summary counts"
            " them, in this week too")

        step = "6"
        check(refused(other, a["id"]), f"deleting {a['id']} through agent {other} wasn't refused (loam's record)")
        with db.write(conn):  # as a memory made earlier: without loam's record, only Honcho can say whose it is
            conn.execute("DELETE FROM memory WHERE conclusion_id = ?", (a["id"],))
        check(refused(other, a["id"]), f"deleting {a['id']} through agent {other} wasn't refused (Honcho's list of its memories)")
        say(f"OK: 6. deleting {a['id']} through agent {other} is refused (404): by loam's record, and without one because it isn't"
            f" among agent {other}'s memories in Honcho")

        step = "7"
        tab(memory.delete_memory, agent, a["id"])
        check(ids(tab(memory.list_memories, agent=agent)["memories"]) == [b["id"]], f"User & Memory still lists {a['id']}, or no longer {b['id']}")
        check(not kind.memories(ctx, agent, 1, 1, only=a["id"])["memories"], f"Honcho still has {a['id']}")
        check(a["id"] not in ids(api("GET", "/memory", token, params={"query": markers[0], "limit": 10})["memories"]), f"recall still finds {a['id']}")
        say(f"OK: 7. deleted {a['id']} through User & Memory's delete route, called as a function: without loam's record, Honcho's"
            f" id filter found it among agent {agent}'s though {b['id']} is newer; it's gone from the list, from recall and from Honcho")

        step = "8"
        ended = api("POST", f"/runs/{run['id']}/end", token, json={"status": "ok"})
        check(ended.get("memory") == {"remember": 3, "recall": 3}, f"the run's audit counts {ended.get('memory')}, not 3 remembered and 3 recalled")
        check(not conn.execute("SELECT 1 FROM memory WHERE agent_id = ? AND conclusion_id IS NULL", (agent,)).fetchone(), "ending the run made a memory")
        for i in made:
            agents.delete(conn, i)
        say(f"OK: 8. ended run {run['id']} without a summary (its audit: 3 remembered, 3 recalled; no memory made of it),"
            f" then deleted agents {agent} and {other}")

        step = "9"
        left = forgotten(list(made), time.monotonic() + wait)
        check(not left and not conn.execute("SELECT 1 FROM agent WHERE forget_memory > 0 AND id IN (?, ?)", (agent, other)).fetchone(),
              f"the memory job didn't empty their peers within {wait:.0f} s ({sum(left.values())} memories left); Settings → Sources says why")
        undeleted = drop_sessions(list(made))
        check(not undeleted, f"Honcho wouldn't delete the test agents' sessions {', '.join(undeleted)}")
        say(f"OK: 9. the memory job deleted {b['id']} with agent {agent}: both agents' peers are empty in Honcho, and their sessions are deleted")
        say(f"OK: agent memory works end to end against {ctx.config.base_url}")
        passed, code = True, 0
    except KeyboardInterrupt:
        code = 130
        failed("interrupted")
    except CheckFailed as exc:
        failed(str(exc))
    except NotFound as exc:
        failed(f"HTTP 404 not_found: {exc}")
    except ApiError as exc:
        failed(f"HTTP {exc.status} {exc.code}: {exc.message}")
    except httpx.HTTPError as exc:
        failed(f"loam's server at {SELF_URL}: {exc}")
    except Exception as exc:  # noqa: BLE001 (any failure: say where and why, then clean up all the same)
        failed(f"{type(exc).__name__}: {exc}")
    finally:
        if not passed:  # also when the handler itself was stopped
            clean_up(waiting=code != 130 and step != "9")
    if passed:
        code = honcho_features(kind, ctx, say, pause=pause, wait=features_wait)
    return code


# --- What your Honcho offers that loam doesn't use yet --------------------------------------------------

WORKS, MISSING, NOT_CONFIGURED, FAILS, NOT_CHECKED = "works", "missing", "not configured", "fails", "not checked"
# Fictional, made up for the check, about nobody real. Honcho's deriver takes a peer's messages in a session only once
# they reach 512 tokens (DERIVER_REPRESENTATION_BATCH_WORK_UNIT_TARGET_TOKENS) or the oldest is 30 minutes old
# (REPRESENTATION_BATCH_MAX_AGE_SECONDS): these are about 3,900 characters, some 860 tokens, well past the first, so
# the check needn't wait for the second. tests/test_memory.py holds them to at least 700.
DERIVER_BATCH = "512 tokens of a peer's messages, or the oldest of them 30 minutes old"
CHECK_MESSAGES = (
    "I'm Mira Okafor, and since 2 March 2026 I lead the restoration of the old lighthouse in Port Avel. The town council"
    " hired me after the storm in January damaged the lantern room, and my contract runs until the end of September 2026."
    " I report to Jonas Brandt, who chairs the council's heritage committee, and I meet him every second Tuesday.",
    "My brother Tomas Okafor is the structural engineer on the lighthouse. He works for a firm in Halden, two hours north"
    " of Port Avel, so he comes down on Thursdays. Last week he found rust in three of the iron ribs that hold the lantern,"
    " and we decided together to replace all twelve ribs rather than repair the three, even though it costs more.",
    "The budget for the restoration is 410,000 euros. The council approved it on 14 April 2026, after I presented the"
    " plan with Tomas. Jonas Brandt asked us to keep the old Fresnel lens, which was made in 1911, and to show it in the"
    " keeper's cottage once the work is finished. The cottage needs a new roof first, which isn't in the budget yet.",
    "Outside work I sing in the Port Avel harbour choir on Wednesday evenings, and I swim in the sea most mornings from"
    " May to October. My daughter Ines is nine and plays the cello; her first concert with the school orchestra is on"
    " 21 June 2026, and I promised her I would be there, so I moved the June council meeting to the following week.",
    "Update on the lighthouse: the new iron ribs arrived on 3 August 2026, two weeks late, so the reopening moved from"
    " 1 September to 15 September 2026. Jonas agreed to the new date. Tomas will stay in Port Avel for the last two weeks"
    " to supervise the lantern installation, and I asked the choir to sing at the reopening ceremony on the pier.",
    "Before the lighthouse I spent eleven years at the maritime museum in Halden, where I ran the conservation workshop."
    " I left in February 2026 because the museum merged with the city archive and my workshop moved to a basement with"
    " no daylight. My old colleague Priya Raman still runs the archive's paper lab, and we have lunch once a month. She was the one who told me about the"
    " lighthouse job, and she still sends me every conservation paper she thinks I might have missed.",
    "The council's heritage committee has five members. Jonas Brandt chairs it, Elena Vos keeps the budget, and the other"
    " three vote on anything over 20,000 euros. Elena told me on 9 May 2026 that the cottage roof could come out of next"
    " year's maintenance fund instead, if I send her a quote before the end of October 2026. I asked two"
    " roofers in Port Avel for quotes on 12 May 2026; the first one came back at 38,000 euros, the second hasn't answered yet.",
    "I live in the harbour master's old house on Quay Street, which I rent from the town. My partner Sam Okoro is a"
    " ferry captain on the Halden line, so he is away three nights a week. We are thinking about buying a small boat"
    " next spring, but we haven't decided between a sailing dinghy and a motor launch."
    " Sam grew up on boats and prefers sails; I get seasick in a swell, so I would rather have the engine and a cabin.",
    "The lantern's new glass comes from a workshop in Bremen that still makes it by hand. The order went in on"
    " 20 May 2026, and they promised delivery by 25 August 2026. If it is late again, the reopening will move to"
    " October, and I would rather open in autumn with the real glass than in September with a temporary acrylic panel."
    " Jonas disagrees: he wants the September date because the regional newspaper has already announced it.",
    "One more thing about Ines: she wants to join the sailing club next summer, when she turns ten. I said yes on the"
    " condition that she keeps up the cello, and Sam will take her to the first lessons because his ferry schedule is"
    " lighter in July. The club's open day is on 6 June 2027, and we have put it in the family calendar already."
    " Her cello teacher, Mr Lindqvist, thinks she could play in the youth orchestra in Halden the year after.",
)
CHECK_INSTRUCTIONS = "Conclude facts about the speaker: the people in their life and work and how they relate to them, with dates written out in full."
CHECK_CONCLUSION = "Mira Okafor leads the restoration of the lighthouse in Port Avel (a test conclusion by scripts/memory-check.sh)"
CHECK_CARD = ["Name: Mira Okafor, a fictional person made up by scripts/memory-check.sh"]


def honcho_features(kind, ctx, say, *, pause, wait: float = HONCHO_WAIT) -> int:
    """What your Honcho offers that loam doesn't use yet, a line each, saying it works, it's missing (this
    Honcho hasn't got it), it's not configured (it needs Honcho's LLM, or one of its settings) or it fails. Asked
    directly, in loam's workspace, of a test peer and a test session of its own, `memory-check-<random>`, with
    fictional messages: never your peer (`owner`) or an agent's. At the end, whatever happened, it deletes the test peer's
    conclusions, empties its card and deletes the session, and says what it couldn't; Honcho can't delete a peer, so the
    test peer stays, empty, as a deleted agent's does. 0, or 1 when a feature fails or something is left behind, 130 on
    Ctrl+C."""
    from loam.integrations import core, honcho

    api = honcho.Api(ctx)
    peer = session = f"memory-check-{goals.new_ulid()[-8:].lower()}"  # 40 random bits: never one before
    states: dict[str, str] = {}
    mids: list[str] = []  # the check's messages, as Honcho made them
    derived: list[dict] = []  # the deriver's conclusions about the test peer
    direct: dict = {}  # the conclusion the check makes itself
    queued: list[str] = []  # work still waiting in Honcho's queue at the end
    code = 0

    def call(method: str, path: str, body: dict | None = None, timeout: float | None = None) -> tuple[int, object]:
        res = api.call(f"{api.ws}{path}", body, method, timeout)
        try:
            return res.status_code, res.json()
        except ValueError:
            return res.status_code, None

    def report(feature: str, state: str, detail: str) -> None:
        states[feature] = state
        say(f"  {feature}: {state}: {detail}")

    def made_by_peer() -> list[dict]:
        found = kind.conclusions(ctx, 1, {"observer_id": peer, "observed_id": peer})["items"]
        return [c for c in found if c.get("observer_id") == peer and c.get("id") != direct.get("id")]

    def drained(query: str) -> tuple[int | None, int | None]:
        """Honcho's queue for the test session or peer: work still pending, and all of it; None when it won't say."""
        status, q = call("GET", f"/queue/status?{query}")
        if status != 200 or not isinstance(q, dict):
            return None, None
        return int(q.get("pending_work_units") or 0) + int(q.get("in_progress_work_units") or 0), int(q.get("total_work_units") or 0)

    def sessions() -> None:
        status, _ = call("POST", "/sessions", {"id": session, "peers": {peer: {}}})
        if status not in (200, 201):
            return report("messages and sessions", FAILS, f"making a session answered HTTP {status}")
        start = datetime.now(UTC) - timedelta(days=len(CHECK_MESSAGES))
        sent = [{"peer_id": peer, "content": text, "created_at": (start + timedelta(days=k)).isoformat()} for k, text in enumerate(CHECK_MESSAGES)]
        status, posted = call("POST", f"/sessions/{session}/messages", {"messages": sent})
        if status != 201 or not isinstance(posted, list) or len(posted) != len(sent):
            return report("messages and sessions", FAILS, f"posting {len(sent)} messages answered HTTP {status}")
        mids[:] = [str(m.get("id")) for m in posted]
        status, listed = call("POST", f"/sessions/{session}/messages/list?page=1&size=50", {})
        got = sorted(str(m.get("id")) for m in listed.get("items", [])) if status == 200 and isinstance(listed, dict) else None
        if got != sorted(mids):
            return report("messages and sessions", FAILS, f"listing them back answered HTTP {status} with {got}")
        report("messages and sessions", WORKS, f"{len(mids)} messages of the test peer in session {session}, dated as written, listed back")

    def message_search() -> None:
        """The search_episodes: Honcho's message search, scoped to the test session, finds the check's messages and
        nothing outside it."""
        if not mids:
            return report("message search", NOT_CHECKED, "the check couldn't post its messages")
        scope = {"session_id": session, "peer_id": {"in": [peer]}}  # as loam scopes it: by peer among others
        status, found = call("POST", "/search", {"query": "lighthouse", "filters": scope, "limit": 20})
        if status in (404, 405):
            return report("message search", MISSING, f"HTTP {status}")
        if status != 200 or not isinstance(found, list):
            return report("message search", FAILS, f"HTTP {status}")
        if not all(isinstance(m, dict) for m in found):
            return report("message search", FAILS, "it answered entries loam can't read")
        got = {str(m.get("id")) for m in found}
        if not got:
            return report("message search", FAILS, "it found none of the check's messages for a word in them")
        if not got <= set(mids):
            return report("message search", FAILS, "it answered messages outside the session it was scoped to")
        # loam narrows the search of an agent not cleared for your profile by metadata too: none of the check's messages has this
        status, none = call("POST", "/search", {"query": "lighthouse", "filters": scope | {"metadata": {"source": "episode"}}, "limit": 20})
        if status != 200 or none != []:
            return report("message search", FAILS, f"a metadata filter none of the check's messages matches answered HTTP {status}"
                                                   f" with {len(none) if isinstance(none, list) else 'something'} of them")
        report("message search", WORKS, f"found {len(got)} of the check's messages for a word in them, none outside its session,"
                                        " and none for a metadata filter they don't match")

    def instructions(props: set[str]) -> None:
        status, s = call("PUT", f"/sessions/{session}", {"configuration": {"custom_instructions": CHECK_INSTRUCTIONS}})
        if status == 422 and "not enabled" in json.dumps(s):
            return report("custom_instructions", NOT_CONFIGURED, "Honcho refuses them: DERIVER_MAX_CUSTOM_INSTRUCTIONS_TOKENS is 0 in its settings")
        if status != 200 or not isinstance(s, dict) or (s.get("configuration") or {}).get("custom_instructions") != CHECK_INSTRUCTIONS:
            return report("custom_instructions", FAILS, f"setting them on the test session answered HTTP {status}")
        if "custom_instructions" not in props:
            return report("custom_instructions", MISSING, "Honcho keeps them on the session, but its configuration (/openapi.json) has no such"
                                                          " field, so nothing reads them; v3.3 or later has it")
        report("custom_instructions", WORKS, "set on the test session; Honcho's configuration has them, for its deriver, summaries, chat and dreams")

    def card() -> None:
        status, _ = call("PUT", f"/peers/{peer}/card", {"peer_card": CHECK_CARD})
        if status in (404, 405):
            return report("peer card get/set", MISSING, f"setting one answered HTTP {status}")
        status, got = call("GET", f"/peers/{peer}/card") if status == 200 else (status, None)
        if status != 200 or not isinstance(got, dict) or got.get("peer_card") != CHECK_CARD:
            return report("peer card get/set", FAILS, f"setting it and reading it back answered HTTP {status}")
        report("peer card get/set", WORKS, "set on the test peer and read back")

    def representation() -> None:
        if not direct:
            return report("representation with search_query", NOT_CHECKED, "the check couldn't make its own conclusion to find")
        status, rep = call("POST", f"/peers/{peer}/representation", {"search_query": "lighthouse restoration", "search_top_k": 5})
        if status in (404, 405):
            return report("representation with search_query", MISSING, f"HTTP {status}")
        text = rep.get("representation") if status == 200 and isinstance(rep, dict) else None
        if not isinstance(text, str) or CHECK_CONCLUSION not in text:
            return report("representation with search_query", FAILS, f"HTTP {status}, without the check's conclusion in it")
        line = next(line.strip() for line in text.splitlines() if CHECK_CONCLUSION in line)  # in the text: so on a line
        # briefing_inputs' people reads a representation a line at a time, one conclusion a line: shown for you to see
        report("representation with search_query", WORKS, f"{len(text)} characters about the test peer, the check's conclusion among"
                                                         f" them; its line: {line[:300]}")

    def chat() -> None:
        status, answer = call("POST", f"/peers/{peer}/chat", {"query": "Who is Tomas Okafor to Mira, and what did he find?",
                                                               "include_evidence": True, "reasoning_level": "minimal"}, CHAT_TIMEOUT)
        if status in (404, 405, 422):
            return report("chat with include_evidence", MISSING, f"HTTP {status}")
        if status != 200 or not isinstance(answer, dict):
            return report("chat with include_evidence", FAILS, f"HTTP {status}")
        evidence = answer.get("evidence")
        if not isinstance(evidence, dict):
            return report("chat with include_evidence", MISSING, "it answered without evidence; v3.2 or later gives it")
        report("chat with include_evidence", WORKS, f"answered in {len(answer.get('content') or '')} characters, with evidence:"
                                                    f" {len(evidence.get('conclusions') or [])} conclusions, {len(evidence.get('messages') or [])} messages")

    def deriver() -> None:
        if not mids:
            return report("the deriver", NOT_CHECKED, "the check couldn't post its messages")
        started = time.monotonic()
        while True:
            derived[:] = made_by_peer()
            pending, total = drained(f"session_id={session}")
            if (derived and not pending) or (pending == 0 and total) or time.monotonic() - started >= wait:
                break
            pause()
        took = time.monotonic() - started
        if derived:
            return report("the deriver", WORKS, f"{len(derived)} conclusions about the test peer from its {len(mids)} messages, within {took:.0f} s")
        if pending:
            queued.append("the deriver's work on the test session")
            return report("the deriver", NOT_CONFIGURED, f"it hasn't taken the check's messages within {wait:.0f} s, though they're past"
                                                         f" its batch ({DERIVER_BATCH}): is Honcho's deriver running, with an LLM"
                                                         " configured (its .env)?")
        if not total:
            return report("the deriver", NOT_CONFIGURED, f"Honcho queued no work for the check's messages within {wait:.0f} s: is reasoning"
                                                         " switched off in its configuration?")
        report("the deriver", NOT_CONFIGURED, "it took the check's messages and concluded nothing: is an LLM configured for it? Honcho's"
                                              " deriver log says")

    def fields() -> None:
        feature = "conclusion level, times_derived, source_message_ids"
        if not direct:
            return report(feature, NOT_CHECKED, "the check couldn't make its own conclusion")
        if lacking := [k for k in ("level", "times_derived", "source_message_ids") if k not in direct]:
            return report(feature, MISSING, f"Honcho's conclusions have no {', '.join(lacking)}; v3.5 has all three")
        own = f"level {direct['level']} and times_derived {direct['times_derived']} on the check's own conclusion"
        if not derived:
            return report(feature, NOT_CONFIGURED, f"{own}; source_message_ids needs the deriver's conclusions")
        if not all(c.get("source_message_ids") and set(map(str, c["source_message_ids"])) <= set(mids) for c in derived):
            return report(feature, FAILS, f"{own}, but the deriver's don't each cite the check's messages")
        report(feature, WORKS, f"{own}; the deriver's {len(derived)} each cite the check's messages"
                               f" (levels {', '.join(sorted({str(c.get('level')) for c in derived}))})")

    def dream() -> None:
        status, _ = call("POST", "/schedule_dream", {"observer": peer, "observed": peer, "dream_type": "omni"})
        if status == 400:
            return report("schedule_dream", NOT_CONFIGURED, "dreams are off in Honcho (DREAM_ENABLED)")
        if status in (404, 405, 422):
            return report("schedule_dream", MISSING, f"HTTP {status}")
        if status not in (200, 202, 204):
            return report("schedule_dream", FAILS, f"HTTP {status}")
        started = time.monotonic()
        if states.get("the deriver") != WORKS:  # dreams run on the deriver, with its LLM: no use waiting for one
            if drained(f"observer_id={peer}")[0]:
                queued.append("a dream of the test peer")
            return report("schedule_dream", NOT_CONFIGURED, f"scheduled (HTTP {status}), but dreams run on Honcho's deriver, with its"
                                                            " LLM, which the deriver's line says doesn't work")
        while (pending := drained(f"observer_id={peer}")[0]) and time.monotonic() - started < wait:
            pause()
        if pending:
            queued.append("a dream of the test peer")
            return report("schedule_dream", NOT_CONFIGURED, f"scheduled, but not run within {wait:.0f} s: is Honcho's deriver busy?")
        report("schedule_dream", WORKS, f"scheduled for the test peer, and Honcho's dreamer ran it within {time.monotonic() - started:.0f} s")

    def probe(feature: str, check, *args) -> None:
        try:
            check(*args)
        except core.RetryableError as exc:  # a 5xx or a timeout: for chat, Honcho's LLM failing or missing
            if feature == "chat with include_evidence":
                report(feature, NOT_CONFIGURED, f"chat needs an LLM configured in Honcho; it failed: {secrets.scrub(str(exc))}")
            else:
                report(feature, FAILS, secrets.scrub(str(exc)))
        except Exception as exc:  # noqa: BLE001 (one feature failing: say so, check the rest)
            report(feature, FAILS, secrets.scrub(f"{type(exc).__name__}: {exc}"))

    def empty(name: str) -> int:
        """A test peer's conclusions deleted, the first page again until it's empty (deleting moves the pages up), and
        its card emptied; how many. Only ever a `memory-check-` peer: CheckFailed for any other."""
        if not name.startswith("memory-check-"):
            raise CheckFailed(f"{name} isn't a test peer")
        n = 0
        for _ in range(memory.SWEEP_PAGES):
            page = [c for c in kind.conclusions(ctx, 1, {"observer_id": name})["items"] if c.get("observer_id") == name]
            if not page:
                break
            for c in page:
                kind.forget(ctx, str(c["id"]))
                n += 1
        else:
            raise CheckFailed(f"more than {memory.SWEEP_PAGES} pages of conclusions")
        if (status := call("PUT", f"/peers/{name}/card", {"peer_card": []})[0]) not in (200, 404, 405):
            raise CheckFailed(f"emptying its card answered HTTP {status}")
        return n

    def listed(what: str) -> list[str]:
        """The ids of Honcho's peers or sessions in loam's workspace that an earlier check made (`memory-check-…`)."""
        names, page = [], 1
        while True:
            status, got = call("POST", f"/{what}/list?page={page}&size=100", {})
            items = got.get("items") if status == 200 and isinstance(got, dict) else None
            if not items:
                return names
            names += [str(i.get("id")) for i in items if isinstance(i, dict) and str(i.get("id")).startswith("memory-check-")]
            page += 1

    def sweep() -> None:
        """What an earlier check left (stopped, or work Honcho's queue did after it): its test peers' conclusions and
        cards, and its sessions. Said, never a failure: what's left is about made-up people only."""
        n, peers, sessions = 0, listed("peers"), listed("sessions")
        try:
            for name in peers:
                n += empty(name)
            for name in sessions:
                call("DELETE", f"/sessions/{name}")
        except Exception as exc:  # noqa: BLE001
            say(f"  Couldn't sweep what earlier checks left ({secrets.scrub(str(exc))}); it's about made-up people only.")
            return
        if n or sessions:
            say(f"  Swept what earlier checks left: {n} conclusions of {len(peers)} test peers, {len(sessions)} sessions.")

    def clean_up() -> list[str]:
        """The test peer's conclusions and card, and the session, each deleted whatever went before; what's left."""
        left, n = [], 0
        try:
            n = empty(peer)
        except Exception as exc:  # noqa: BLE001 (the session is still deleted)
            left.append(f"conclusions or the card of test peer {peer} ({secrets.scrub(str(exc))})")
        try:
            if (status := call("DELETE", f"/sessions/{session}")[0]) not in (200, 202, 204, 404):
                left.append(f"session {session} (HTTP {status})")
        except Exception as exc:  # noqa: BLE001
            left.append(f"session {session} ({secrets.scrub(str(exc))})")
        if not left:
            say(f"Cleaned up in Honcho: deleted {n} conclusions of test peer {peer}, emptied its card and deleted session {session}"
                " (Honcho deletes its messages in the background). The test peer stays, empty: Honcho can't delete a peer.")
        return left

    left: list[str] = []
    try:
        try:
            schema = ctx.http.get(f"{ctx.config.base_url}/openapi.json").json()  # FastAPI's, outside Honcho's auth
        except (core.IntegrationError, ValueError):
            schema = {}
        schema = schema if isinstance(schema, dict) else {}
        version = str((schema.get("info") or {}).get("version") or "unknown")
        props = set(((schema.get("components") or {}).get("schemas") or {}).get("WorkspaceConfiguration", {}).get("properties") or {})
        say(f"Honcho {version} at {ctx.config.base_url}: what loam doesn't use yet, with test peer {peer} and fictional messages:")
        sweep()
        status, _ = call("POST", "/peers", {"id": peer})
        if status not in (200, 201):
            raise CheckFailed(f"making the test peer answered HTTP {status}")
        probe("messages and sessions", sessions)
        probe("message search", message_search)
        probe("custom_instructions", instructions, props)
        probe("peer card get/set", card)
        status, made = call("POST", "/conclusions", {"conclusions": [{"content": CHECK_CONCLUSION, "observer_id": peer, "observed_id": peer}]})
        direct.update(made[0] if status == 201 and isinstance(made, list) and made and isinstance(made[0], dict) else {})
        probe("representation with search_query", representation)
        probe("chat with include_evidence", chat)
        probe("the deriver", deriver)
        probe("conclusion level, times_derived, source_message_ids", fields)
        probe("schedule_dream", dream)
    except KeyboardInterrupt:
        code = 130
        say("FAILED: Honcho's features: interrupted", True)
    except Exception as exc:  # noqa: BLE001 (say why, then clean up all the same)
        code = 1
        say(f"FAILED: Honcho's features: {secrets.scrub(f'{type(exc).__name__}: {exc}')}", True)
    finally:
        try:
            previous = signal.signal(signal.SIGINT, signal.SIG_IGN)  # a Ctrl+C mustn't stop the cleanup halfway
        except ValueError:  # not the main thread
            previous = None
        try:
            left = clean_up()
        finally:
            if previous is not None:
                signal.signal(signal.SIGINT, previous)
    if queued:
        say(f"Still queued in Honcho: {' and '.join(queued)}; whatever it makes is about test peer {peer} only, never you.")
    if left:
        say(f"Left behind in Honcho: {'; '.join(left)}. Nothing of yours is in it: delete it in Honcho, or run the check again later.", True)
        code = code or 1
    counts = {s: list(states.values()).count(s) for s in (WORKS, NOT_CONFIGURED, MISSING, FAILS, NOT_CHECKED) if s in states.values()}
    if code == 0 and FAILS not in counts and NOT_CHECKED not in counts:
        say(f"OK: Honcho's features: {', '.join(f'{s} {n}' for s, n in counts.items())}")
    elif code == 0:
        say(f"FAILED: Honcho's features: {', '.join(f'{s} {n}' for s, n in counts.items())}; why is above", True)
        code = 1
    return code


# --- Before Honcho changes: an export of every memory, and the eval's runner ------------------------------

EXPORT_FIELDS = ("id", "created_at", "agent_id", "agent", "observer", "observed", "source", "run_id", "message_id", "comment_id",
                 "goal_id", "restricted", "waiting", "level", "times_derived", "session_id", "source_message_ids", "text")
EVAL_CATEGORIES = ("updates", "timing", "across sessions", "roles", "abstain")
EVAL_RECALLED = 3  # each agent's closest memories kept in the sheet, as that agent's own recall would rank them
EVAL_FIELDS = ("n", "category", "question", "expected", "recall", "recall_ids", "chat", "chat_evidence", "recall_score", "chat_score", "notes")


def _honcho_of(conn: sqlite3.Connection, settings: Settings, transport=None):
    """The Honcho integration's kind and context, as the server's; LookupError when memory isn't set up or is off."""
    from loam.integrations import engine, store

    integration = memory._integration(conn)
    if integration is None or not integration["enabled"]:
        raise LookupError(memory.OFF)
    env = engine.Env(settings, secrets.SecretStore(settings), transport)
    return store.kind_of(integration)(), engine.make_ctx(env, integration, []), env


def memory_export(conn: sqlite3.Connection, settings: Settings, fmt: str, out=None, transport=None) -> int:
    """Every conclusion in loam's workspace in Honcho, oldest first, and the memories still waiting in loam, each with
    its agent, loam's record (source, run, message, comment) and its text, as JSON or CSV on stdout
    (scripts/memory-export.sh: a copy of today's memories before Honcho changes). Read-only: it lists, in Honcho
    and in loam, and writes nothing in either. Those above standard are in it, marked, and one without loam's record
    counts as restricted (ADR 0018, ADR 0066); a conclusion of no agent of loam's (another client's, a test peer's) has no agent."""
    from loam.integrations import core, honcho

    out = out or sys.stdout
    try:
        kind, ctx, _ = _honcho_of(conn, settings, transport)
        found, page = [], 1
        # staff-engineer: oldest first, so one made meanwhile lands on the last page and isn't skipped; one deleted
        # meanwhile can still shift a page. Export at a quiet moment; the owner's few thousand fit in memory. Paged until
        # a page comes back empty, not by `pages`: with Honcho's cache on, its count can be a minute old.
        while got := kind.conclusions(ctx, page, {}, oldest_first=True)["items"]:
            found += got
            page += 1
    except (core.IntegrationError, secrets.SecretError) as exc:
        print(f"loam: Honcho can't be asked ({secrets.scrub(str(exc))}); nothing was exported", file=sys.stderr)
        return 1
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM agent")}
    agent_of = lambda observer: int(observer[6:]) if str(observer).startswith("agent-") and observer[6:].isdigit() else None  # noqa: E731
    shown = memory._joined(conn, [{"id": str(c.get("id")), "text": str(c.get("content") or ""), "created_at": c.get("created_at"),
                                   "agent_id": agent_of(c.get("observer_id"))} for c in found])
    rows = [m | {"observer": c.get("observer_id"), "observed": c.get("observed_id"), "level": c.get("level"),
                 "times_derived": c.get("times_derived"), "session_id": c.get("session_id"), "source_message_ids": c.get("source_message_ids")}
            for c, m in zip(found, shown)]
    rows += [memory._shown(r, None) | {"observer": honcho.peer(r["agent_id"]), "observed": honcho.OWNER_PEER}
             for r in conn.execute(f"{memory._RECORD} WHERE m.conclusion_id IS NULL ORDER BY m.id")]
    rows = [{k: (names.get(r["agent_id"]) if k == "agent" else r.get(k)) for k in EXPORT_FIELDS} for r in rows]
    if fmt == "json":
        json.dump({"exported_at": datetime.now(UTC).isoformat(timespec="seconds"), "honcho": ctx.config.base_url,
                   "workspace": honcho.workspace(), "memories": rows}, out, ensure_ascii=False, indent=1)
        out.write("\n")
    else:
        out.write(_csv(EXPORT_FIELDS, [{k: " ".join(v) if isinstance(v, list) else v for k, v in r.items()} for r in rows]).decode())
    print(f"exported {len(rows)} memories ({sum(r['restricted'] for r in rows)} above standard, {sum(r['waiting'] for r in rows)} waiting)",
          file=sys.stderr)
    return 0


# --- The migration: your past words, sent once ------------------------------------------------------------

DERIVED_PER_MESSAGE = 8  # conclusions Honcho's deriver makes of one short message, as measured (docs/OPERATIONS.md L2 shows yours)


USAGE_DAYS = 14  # memory usage's window by default: two weeks, as asked before the pre-load decision
USAGE_FIELDS = ("agent", "trigger", "runs", "pulled", "recalled", "asked", "searched", "remembered", "episode", "ask_capped")


def memory_usage(conn: sqlite3.Connection, settings: Settings, days: int, fmt: str = "text", out=None, now: datetime | None = None) -> int:
    """How agents use memory (scripts/memory-usage.sh, docs/OPERATIONS.md L15): per agent and trigger, the runs that ended in
    the last `days` (by when they started) and how many of them called memory at all (`pulled`: recall, ask_memory or
    search_episodes), each tool apart, `remember`, how many kept an episode, and how many had an ask refused at
    memory.ASK_CAP. A `recall` counts owner_card and briefing_inputs' people lookups (memory.about) too: both are
    logged as recalls, so the agent that writes the briefing has one in each run whose day's events name people, whether it chose to recall or not.
    staff-engineer: an action of their own in memory_log (a rebuild of its CHECK, as migration 0069 did) is the way up
    if that misleads. Runs that never ended (expired, crashed) aren't counted. From loam's own records (memory_log, agent_run, memory_episode): Honcho
    isn't asked, so it works with memory off. Every call counts, whatever its outcome. A chat run keeps no episode, so
    its `episode` is null. An episode is counted while loam keeps its row: deleting an agent's memories drops them.
    Read-only. Text, a row per agent and trigger, with shares of the runs; or JSON, the counts."""
    out = out or sys.stdout
    since = runs._iso((now or datetime.now(UTC)) - timedelta(days=days))
    called = lambda actions: ("EXISTS (SELECT 1 FROM memory_log l WHERE l.run_id = r.id AND l.action IN"  # noqa: E731
                              f" ({', '.join(repr(a) for a in actions)}))")
    rows = conn.execute(
        f"SELECT a.name AS agent, r.trigger, count(*) AS runs, sum({called(('recall', 'ask', 'search'))}) AS pulled,"
        f" sum({called(('recall',))}) AS recalled, sum({called(('ask',))}) AS asked, sum({called(('search',))}) AS searched,"
        f" sum({called(('remember',))}) AS remembered,"
        " CASE WHEN r.trigger = 'chat' THEN NULL ELSE sum(EXISTS (SELECT 1 FROM memory_episode e WHERE e.run_id = r.id"
        " AND e.session IS NOT NULL)) END AS episode,"
        " sum(EXISTS (SELECT 1 FROM memory_log l WHERE l.run_id = r.id AND l.action = 'ask' AND l.outcome = 'refused')) AS ask_capped"
        " FROM agent_run r JOIN agent a ON a.id = r.agent_id WHERE r.ended_at IS NOT NULL AND r.started_at >= ?"
        " GROUP BY r.agent_id, r.trigger ORDER BY a.name COLLATE NOCASE, r.agent_id, r.trigger", (since,)).fetchall()
    found = [{k: r[k] for k in USAGE_FIELDS} for r in rows]
    if fmt == "json":
        json.dump({"days": days, "since": since, "rows": found}, out, indent=2)
        out.write("\n")
        return 0
    if not found:
        print(f"OK: no runs ended in the last {_counted(days, 'day')}; nothing to count", file=out)
        return 0
    share = lambda n, of: "-" if n is None else f"{n} ({round(100 * n / of)}%)"  # noqa: E731
    table = [("Agent", "Trigger", "Runs", "Any recall", "recall", "ask_memory", "search_episodes", "remember", "Episode",
              "Ask capped")]
    table += [(r["agent"], r["trigger"], str(r["runs"]), *(share(r[k], r["runs"]) for k in USAGE_FIELDS[3:])) for r in found]
    widths = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
    for row in table:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip(), file=out)
    total = sum(r["runs"] for r in found)
    print(f"OK: {_counted(total, 'run')} of {_counted(len({r['agent'] for r in found}), 'agent')} in the last"
          f" {_counted(days, 'day')}, since {since}", file=out)
    return 0


def days(value: str) -> int:
    """`--days`: a whole number of days, 1 to 366; ValueError otherwise (argparse says so)."""
    if not re.fullmatch(r"[1-9]\d{0,2}", value) or int(value) > 366:
        raise ValueError(f"--days wants a number of days from 1 to 366, not {value!r}")
    return int(value)


def month(value: str) -> str:
    """`--since`'s month, YYYY-MM; ValueError otherwise."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise ValueError(f"--since wants a month as YYYY-MM, e.g. 2026-09, not {value!r}")
    return value


def _counted(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def _kept_then(conn: sqlite3.Connection, agent_id: int, at: str) -> bool:
    """Whether the agent kept memories at `at`, when your words reached it (4a′): its version then, the latest saved at
    or before it, compared as instants (a date may carry an offset); with none that early, its first, since nothing
    reaches an agent before it exists. One saved before the switch existed (migration 112) counts as on, as the column's
    default does."""
    row = conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? AND julianday(created_at) <= julianday(?)"
                       " ORDER BY version DESC LIMIT 1", (agent_id, at)).fetchone() \
        or conn.execute("SELECT snapshot_json FROM agent_version WHERE agent_id = ? ORDER BY version LIMIT 1", (agent_id,)).fetchone()
    return row is None or bool(json.loads(row[0]).get("keep_memories", 1))


def memory_backfill(conn: sqlite3.Connection, settings: Settings, since: str | None, dry_run: bool, out=None) -> int:
    """Your words loam still holds that reached an agent and aren't in memory yet (scripts/memory-backfill.sh, docs/OPERATIONS.md
    L14): each comment of yours that put an item in an agent's inbox when you posted it (it mentioned the agent,
    or the agent follows the thread), on a goal that isn't in the trash, and each channel message of yours that did
    (your own text, the gateway proved it yours), sent through memory.yours exactly as if you wrote it today: its own
    date, its session, its level as they'd be today, and the agents' own memories of it where they'd keep one
    and don't have one already (kept while your words didn't go to memory). Oldest first; `since` (YYYY-MM): from that
    month on, in loam's timezone. No agent's own memory of words that reached it while its memory was switched off (ADR 0063's
    4a′: `_kept_then`, by when they reached it, never a message's own date), nor while it is now (memory.keep). The memory job sends today's memories and words first, then memory.BACKFILL_SENDS
    of these a tick. Prints how many, by source and by month, how many above standard, the deriver's work and the agents'
    own memories; `dry_run` writes them in a transaction it rolls back, so its counts are the real run's and nothing is
    kept. A word memory has by its ref (sent when you wrote it, or by an earlier backfill) is left out: a second run
    sends nothing new. What reached whom is read before the write lock is taken, so the thread scans never hold it.

    staff-engineer: "reached an agent" is loam's own record of it, an inbox item of yours, so the rule as it was applied
    when you wrote it; one an edit added (a mention, within the minute or after) never counts, as an edit never sent
    your words: an item counts only from before the comment's last edit and within a minute of its posting. Its
    ceilings: an item of an earlier edit within that minute, followed by another edit, counts; words from before the
    inbox have none and stay out; a word that reached only agents deleted since stays out (memory.yours needs an
    agent); a message is held for 30 days, so older ones are gone; and a message with no date of its own is dated
    today, as it would be today."""
    from loam import comments, inbound, inbox  # each imports memory; their rule for what your words are is theirs to say
    from loam.integrations.scheduler import TICK

    out = out or sys.stdout
    integration = memory._integration(conn)
    if integration is None or not integration["enabled"]:
        raise LookupError(memory.OFF)
    if not memory._words_on(integration):
        raise LookupError("Send my words to memory is off (Settings → Sources → Memory): switch it on first; nothing was written")
    tz = ZoneInfo(settings.timezone)
    month_of = lambda at: datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(tz).strftime("%Y-%m")  # noqa: E731
    reached_of = lambda row: {int(a) for a in row["reached"].split(",")}  # noqa: E731
    live = f"JOIN agent a ON a.id = i.agent_id AND a.deleted_at IS NULL AND a.id <> {agents.OWNER_ID}"
    found: dict[str, tuple[set[int], dict, list]] = {}  # ref: (the agents it reached, memory.yours' words, its comment or items)
    marks: dict[str, bool] = {}  # whether each thread is above standard, worked out once
    for row in conn.execute(f"SELECT c.*, group_concat(DISTINCT i.agent_id) AS reached FROM comment c JOIN inbox_item i ON i.comment_id = c.id"
                            " AND i.created_at < strftime('%Y-%m-%dT%H:%M:%fZ', c.created_at, '+1 minute')"
                            f" AND (c.edited_at IS NULL OR i.created_at < c.edited_at) {live} WHERE c.author_id = ? GROUP BY c.id",
                            (agents.OWNER_ID,)).fetchall():
        try:
            goals.find(conn, row["goal_id"])
        except NotFound:
            continue  # in the trash, or gone
        if (thread := inbox.thread_of(row["goal_id"])) not in marks:
            marks[thread] = comments.restricted_thread(conn, row["goal_id"])
        said = comments.words(conn, row, marks[thread])
        found[said["ref"]] = (reached_of(row), said, [row["id"]])
    for row in conn.execute(f"SELECT m.*, group_concat(DISTINCT i.agent_id) AS reached FROM item m JOIN inbox_item i ON i.message_id = m.id"
                            f" {live} WHERE m.item_type = 'message' AND m.provenance = 'owner' GROUP BY m.id ORDER BY m.id").fetchall():
        data, source = inbound._data(row), conn.execute("SELECT * FROM integration_source WHERE id = ?", (row["source_id"],)).fetchone()
        acct = source and agents.account(conn, source["integration_id"])
        if not acct or not data["own"]:
            continue
        said = inbound.words(acct, source, row, data, private=bool(private_rules.messages(conn, [row["id"]])))  # kept at private
        reached, first, items = found.get(said["ref"], (set(), said, []))  # one message on two accounts: once, private if either is
        found[said["ref"]] = (reached | reached_of(row), first | {"restricted": max(first["restricted"], said["restricted"])}, items + [row["id"]])
    todo = [(said | {"at": said["at"] or memory._iso()}, reached, ids) for reached, said, ids in found.values() if said["text"].strip()]
    todo = sorted((w for w in todo if since is None or month_of(w[0]["at"]) >= since), key=lambda w: (w[0]["at"], w[0]["ref"]))

    conn.execute("BEGIN IMMEDIATE")  # one transaction: what's counted is what's written, and a dry run rolls all of it back
    try:
        sent = {r[0] for r in conn.execute("SELECT ref FROM memory_message WHERE ref IN (SELECT value FROM json_each(?))",
                                           (json.dumps([w[0]["ref"] for w in todo]),))}
        words_before, memories_before = (conn.execute(f"SELECT coalesce(max(id), 0) FROM {t}").fetchone()[0] for t in ("memory_message", "memory"))
        for said, reached, ids in todo:
            if said["ref"] in sent:
                continue
            column = "comment_id" if said["source"] == "comment" else "message_id"
            had = {r[0] for r in conn.execute(f"SELECT agent_id FROM memory WHERE {column} IN (SELECT value FROM json_each(?))", (json.dumps(ids),))}
            # When they reached each agent (4a′): a comment when you posted it, a message when it arrived, never its sender's date.
            reached_at = {a: said["at"] if column == "comment_id" else conn.execute(
                "SELECT min(created_at) FROM inbox_item WHERE agent_id = ? AND message_id IN (SELECT value FROM json_each(?))",
                (a, json.dumps(ids))).fetchone()[0] for a in reached - had}
            own = [a for a in sorted(reached - had) if _kept_then(conn, a, reached_at[a])]
            memory.yours(conn, sorted(reached), **said, backfill=True, own=own)
        kept = conn.execute("SELECT source, level, created_at FROM memory_message WHERE id > ? ORDER BY id", (words_before,)).fetchall()
        own = conn.execute("SELECT count(*) FROM memory WHERE id > ?", (memories_before,)).fetchone()[0]
    except BaseException:
        conn.rollback()
        raise
    if dry_run:
        conn.rollback()
    else:
        conn.commit()

    n = len(kept)
    print(f"{n} of your words reached an agent and aren't in memory yet" + (f", from {since} on" if since else "") + (":" if n else ""), file=out)
    if not n:
        return 0
    sources = lambda rows: ", ".join(_counted(sum(r["source"] == s for r in rows), s) for s in ("comment", "message"))  # noqa: E731
    print(f"  {sources(kept)}", file=out)
    for m in sorted({month_of(r["created_at"]) for r in kept}):
        those = [r for r in kept if month_of(r["created_at"]) == m]
        print(f"  {m}: {len(those)} ({sources(those)})", file=out)
    print(f"  above standard: {sum(r['level'] > 0 for r in kept)}", file=out)
    print(f"  Honcho's deriver: {_counted(n, 'message')}, about {_counted(n * DERIVED_PER_MESSAGE, 'conclusion')} (about"
          f" {DERIVED_PER_MESSAGE} a message), a call to your Honcho's LLM for each batch", file=out)
    print(f"  the agents' own memories of them: {own}", file=out)
    if not dry_run:
        print(f"kept {n} of your words for memory, oldest first: the memory job sends today's first, then {memory.BACKFILL_SENDS} of these"
              f" every {TICK:.0f} s; Settings → Sources → Memory shows how many are sent", file=out)
    return 0


def eval_questions(text: str) -> list[dict]:
    """The eval's questions file (docs/memory-eval-example.json): a JSON list of {category, question, expected}, the
    expected answer optional, for whoever scores. ValueError saying which one is wrong."""
    try:
        items = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"the questions file isn't JSON: {exc}") from None
    if not isinstance(items, list) or not items:
        raise ValueError("the questions file must be a JSON list of questions")
    for n, q in enumerate(items, 1):
        if not isinstance(q, dict) or set(q) - {"category", "question", "expected"}:
            raise ValueError(f"question {n}: an object with category, question and (optionally) expected, nothing else")
        if q.get("category") not in EVAL_CATEGORIES:
            raise ValueError(f"question {n}: category must be one of {', '.join(EVAL_CATEGORIES)}")
        if not isinstance(q.get("question"), str) or not 1 <= len(q["question"].strip()) <= 500:
            raise ValueError(f"question {n}: a question of 1 to 500 characters")
        if not isinstance(q.get("expected", ""), str):
            raise ValueError(f"question {n}: expected must be text")
    return items


def memory_eval(conn: sqlite3.Connection, settings: Settings, text: str, out=None, transport=None) -> int:
    """The memory eval's runner (scripts/memory-eval.sh): each question asked through today's recall
    (User & Memory's search, over every agent's memories as you see them, those above standard included: the most an agent's
    recall could find) and through Honcho's workspace chat, over all of loam's workspace (v3.1 or later, with an LLM;
    evidence since v3.2), where Honcho has it. Writes a tar on stdout: answers.csv, the two answers side by side with
    empty score columns for scoring by hand, summary.csv, a row per category to total them in, and run.json, what was
    asked of what. Read-only, as the export; your answers are private, so the script keeps them on your machine."""
    from loam.integrations import core, honcho

    out = out or sys.stdout.buffer
    try:
        questions = eval_questions(text)
        kind, ctx, env = _honcho_of(conn, settings, transport)
    except (ValueError, LookupError) as exc:
        print(f"loam: {exc}", file=sys.stderr)
        return 1
    you = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(integrations=env)))  # what User & Memory's route uses of a request
    api, chat_off, answers = honcho.Api(ctx), None, []
    for n, q in enumerate(questions, 1):
        try:
            found = memory.list_memories(you, conn, q=q["question"].strip())["memories"]  # each agent's closest, then each one's next…
            recalled = sorted((m for i, m in enumerate(found) if [x["agent_id"] for x in found[:i]].count(m["agent_id"]) < EVAL_RECALLED),
                              key=lambda m: m["agent_id"])  # …so each agent's own closest EVAL_RECALLED, grouped by agent, in its order
        except ApiError as exc:
            print(f"loam: question {n}: recall answered {exc.status} {exc.code}: {exc.message}; nothing was written", file=sys.stderr)
            return 1
        chat, evidence = "", ""
        if chat_off is None:
            try:
                res = api.call(f"{api.ws}/chat", {"query": q["question"].strip(), "include_evidence": True, "reasoning_level": "low"},
                               timeout=CHAT_TIMEOUT)
                answer = res.json() if res.status_code == 200 else None
            except (ValueError, secrets.SecretError, core.IntegrationError) as exc:  # a 5xx or a timeout among them
                res, answer = None, None
                chat_off = f"Honcho's chat failed ({secrets.scrub(str(exc)) or type(exc).__name__}): it needs an LLM configured in Honcho"
            if res is not None and not isinstance(answer, dict):
                chat_off = (f"Honcho has no workspace chat (HTTP {res.status_code}); v3.1 or later has it" if res.status_code in (404, 405)
                            else f"Honcho's chat answered HTTP {res.status_code}")
            if chat_off is None:
                chat = str(answer.get("content") or "")
                cited = (answer.get("evidence") or {}).get("conclusions") if isinstance(answer.get("evidence"), dict) else None
                evidence = "no evidence (v3.2 or later gives it)" if cited is None else " ".join(str(c.get("id")) for c in cited)
        answers.append({"n": n, "category": q["category"], "question": q["question"].strip(), "expected": q.get("expected", ""),
                        "recall": "\n".join(f"agent {m['agent_id']} #{[x['agent_id'] for x in recalled[:k]].count(m['agent_id']) + 1}: {m['text']}"
                                            f" ({m['source'] or 'unknown'}{', above standard' if m['restricted'] else ''})" for k, m in enumerate(recalled)),
                        "recall_ids": " ".join(str(m["id"]) for m in recalled), "chat": chat if chat_off is None else f"not asked: {chat_off}",
                        "chat_evidence": evidence, "recall_score": "", "chat_score": "", "notes": ""})
        print(f"asked {n} of {len(questions)}", file=sys.stderr)
    summary = [{"category": c, "questions": len(rows), "with an expected answer": sum(bool(r["expected"]) for r in rows),
                "recall found something": sum(bool(r["recall"]) for r in rows),
                "chat answered": sum(bool(r["chat"]) and not r["chat"].startswith("not asked: ") for r in rows),
                "highest score": 2 * len(rows), "recall score": "", "chat score": ""}
               for c in (*EVAL_CATEGORIES, "all") if (rows := [r for r in answers if c in (r["category"], "all")])]
    try:
        version = str((ctx.http.get(f"{ctx.config.base_url}/openapi.json").json().get("info") or {}).get("version") or "unknown")
    except (core.IntegrationError, ValueError, AttributeError):
        version = "unknown"
    run = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "questions": len(questions),
           "questions_sha256": hashlib.sha256(text.encode()).hexdigest(), "honcho": ctx.config.base_url, "honcho_version": version,
           "recall": f"User & Memory's search, each agent's {EVAL_RECALLED} closest memories (its own recall's ranking), grouped by agent",
           "chat": chat_off or "Honcho's workspace chat over loam's workspace, reasoning level low, with evidence",
           "scoring": "per answer 0 (wrong or nothing), 1 (partly right) or 2 (right); for abstain, 2 when it says memory doesn't know"}
    _tar(out, {"answers.csv": _csv(EVAL_FIELDS, answers), "summary.csv": _csv(tuple(summary[0]), summary),
               "run.json": json.dumps(run, indent=1).encode() + b"\n"})
    return 0


def _tar(out, files: dict[str, bytes]) -> None:
    """These files as a tar on `out`, each readable by you only, for a script to unpack on the host."""
    with tarfile.open(fileobj=out, mode="w|") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
            tar.addfile(info, io.BytesIO(data))
    out.flush()


def _csv(fields: tuple, rows: list[dict]) -> bytes:
    """A CSV for a spreadsheet. A memory's text is anyone's (an agent's summary of a newsletter, say), so a cell a
    spreadsheet would run as a formula (= + - @, a tab, a return first) starts with ' instead: shown, never run."""
    text = io.StringIO()
    writer = csv.DictWriter(text, fields)
    writer.writeheader()
    writer.writerows({k: "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v for k, v in r.items()}
                     for r in rows)
    return text.getvalue().encode()


def vault_add(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace, out=print) -> int:
    """Add a vault (docs/OPERATIONS.md M2), or change the one with this address: read and write, synced every 5 minutes,
    its one source discovered and the sync switched on (the server's scheduler starts it within 30 s). Prints its id."""
    from loam.errors import Invalid
    from loam.http import ApiError
    from loam.integrations import core, engine, store
    from loam.integrations.vault import Vault, repository_key

    try:  # checked first: a vault that has this repository keeps its own address, so nothing else would check this one
        store._check_config(core.KINDS["vault"], {"url": args.url})
    except Invalid as exc:
        print(f"loam: {exc}", file=sys.stderr)
        return 1
    key = repository_key(args.url)
    found = [r for r in store.list_integrations(conn)
             if r["kind"] == "vault" and repository_key(store._loads(r["config_json"], {}).get("url") or "") == key]
    old = store._loads(found[0]["config_json"], {}) if found else {}
    # Hidden and append-only paths are only ever added here, in order and once each; only Settings takes one away, so
    # no run of this shows an agent what was hidden.
    # The address a vault was added with stays, however it's typed again: it's its clone's remote.
    # Its level (ADR 0066): as given, else the one it has (one raised in Settings with a code stays), else a new one's.
    config = {"url": old.get("url") or args.url, "branch": args.branch, "level": args.level or old.get("level") or levels.DEFAULT,
              **{k: list(dict.fromkeys([*old.get(k, []), *given])) for k, given in (("hidden_paths", args.hidden),
                                                                                   ("append_only_paths", args.append_only))}}
    if found:  # what's set in Settings only (your commit addresses, its Obsidian name, its lint and index settings) stays as it is
        config |= {k: old[k] for k in ("owner_emails", "obsidian_vault", "lint_paths", "index_paths", "generated_index_paths", "index_section",
                                       "index_row", "summary_paths") if k in old}
    tags = [args.tag] if args.tag else []  # none: a vault with no scope of its own (Meetings)
    changes = {"name": args.name, "default_tags": tags, "config": config, "secret_refs": {"token": args.token_ref}}
    try:
        # staff-engineer: its level with no code (ADR 0066 §8: ADR 0061 leaves the host's command line out, a shell on
        # loam's host being yours already), but audited as Settings' change would be, in the same write.
        levelled = store.level_changed(core.KINDS["vault"], config, found[0] if found else None)
        with db.write(conn):
            if found:
                row = store.update_integration(conn, found[0]["id"], changes)
            else:
                row = store.create_integration(conn, kind="vault", name=args.name, permission="read_write", default_tags=tags,
                                               config=config, secret_refs={"token": args.token_ref}, interval_s=Vault.interval_s)
            if levelled:
                secrets.audit_destination(conn, row["id"], row["name"], "changed" if found else "created", levelled, None, "cli")
        if levelled:
            secrets.log_destination(row["id"], row["name"], "changed" if found else "created", levelled, None)
        env = engine.Env(settings, secrets.SecretStore(settings))
        sources = engine.discover(env, conn, row["id"])
    except ApiError as exc:
        print(f"loam: {exc.message}", file=sys.stderr)
        return 1
    if not row["enabled"]:
        row = store.update_integration(conn, row["id"], {"enabled": True})
    out(f"{row['id']}\t{'changed' if found else 'added'}\t{sources[0]['name']}")
    return 0


def mattermost_add(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace, out=print, err=None, *, transport=None) -> int:
    """Add an agent's own Mattermost account (docs/OPERATIONS.md Q2), or change the one it has: the server, the token by
    reference, Test, Discover (its direct messages synced), switched on; you, by your username, one of your addresses
    on Mattermost; and the agent's grant to send from it. Prints its id, added or changed, and what it found, tab-separated."""
    from loam.errors import Invalid
    from loam.integrations import core, engine, mattermost, store

    err = err or (lambda line: print(line, file=sys.stderr))
    agent = conn.execute("SELECT * FROM agent WHERE name = ? COLLATE NOCASE AND deleted_at IS NULL", (args.agent.strip(),)).fetchone()
    if agent is None:
        err(f"loam: there's no agent {args.agent}")
        return 1
    env = engine.Env(settings, secrets.SecretStore(settings), transport)
    found = conn.execute("SELECT a.integration_id FROM account a JOIN integration i ON i.id = a.integration_id"
                         " WHERE a.agent_id = ? AND a.type = 'agent' AND i.kind = 'mattermost' ORDER BY a.integration_id", (agent["id"],)).fetchone()
    connection = {"config": {"url": args.url}, "secret_refs": {"token": args.token_ref}}
    try:
        if found:
            acct_id = gateway.update_account(conn, found[0], dict(connection))["integration_id"]
        else:
            acct_id = gateway.create_account(conn, {"connector": "mattermost", "name": f"{agent['name']} on Mattermost", "type": "agent",
                                                    "agent_id": agent["id"]} | connection)["integration_id"]
        kind = mattermost.Mattermost()
        ctx = engine.make_ctx(env, store.get_integration(conn, acct_id), [])
        [(ok, said)] = kind.check(ctx)
        if not ok:
            err(f"loam: {secrets.scrub(said)}")
            return 1
        you = kind.user_id(ctx, args.you)
        if you is None:
            err(f"loam: Mattermost has no user @{args.you.strip().lstrip('@').lower()}")
            return 1
        if you == mattermost.Api(ctx).me()["id"]:  # the bot itself: it would make the agent's own posts yours
            err(f"loam: @{args.you.strip().lstrip('@').lower()} is the account's own user, not you: give your own username")
            return 1
        sources = engine.discover(env, conn, acct_id)
        # Your address before the account is switched on: a first sync in between would label your posts `unknown`
        # for good (ADR 0009), and one refused leaves it off. It's asked of this account too, though it isn't on yet.
        gateway.add_recipient(conn, agents.OWNER_ID, "mattermost", you, env, adding=acct_id)
        store.update_integration(conn, acct_id, {"enabled": True})
        grants = agents.grants(agents.get(conn, agent["id"]))
        before = next((g for g in grants if g["account_id"] == acct_id), {})
        grant = {"account_id": acct_id, "level": "send"} | ({"resources": before["resources"]} if before.get("resources") is not None else {})
        # its clearance raised to the account's level when lower (a new account is restricted), audited (ADR 0066)
        agents.update_from_host(conn, agent["id"], {"grants_json": json.dumps([g for g in grants if g["account_id"] != acct_id] + [grant])})
    except (Invalid, ApiError, core.IntegrationError, secrets.SecretError) as exc:
        err(f"loam: {secrets.scrub(exc.message if isinstance(exc, ApiError) else str(exc))}")
        return 1
    synced = sum(1 for s in sources if s["visible"])
    level = gateway.get_account(conn, acct_id)["level"]  # restricted for a new one (ADR 0066): a run that reads it is raised to restricted until you lower it
    out(f"{acct_id}\t{'changed' if found else 'added'}\t{said}; you are @{args.you.strip().lstrip('@').lower()}; {synced} of {len(sources)} synced;"
        f" level {level}")
    return 0


def kindle_add(conn: sqlite3.Connection, out=print) -> int:
    """Kindle for the browser extension (scripts/kindle-extension.sh, docs/OPERATIONS.md J11): the integration added if
    there's none, switched on if it's off, and a new push token for one browser. Prints its id, what changed (added,
    switched on, unchanged) and the token, tab-separated: the only time the token is shown."""
    from loam.integrations import push, store

    row = next((r for r in store.list_integrations(conn) if r["kind"] == "kindle"), None)
    what = "unchanged" if row else "added"
    if row is None:
        row = store.create_integration(conn, kind="kindle", name="Kindle", permission="read", default_tags=[], config={}, secret_refs={})
    if not row["enabled"]:
        row = store.update_integration(conn, row["id"], {"enabled": True})
        what = "switched on" if what == "unchanged" else what
    _, token = push.issue(conn, row["id"])
    out(f"{row['id']}\t{what}\t{token}")
    return 0


def _cmd_kindle_check(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    """scripts/kindle-extension.sh --check's call (docs/OPERATIONS.md J11): the extension's saved pages on stdin, read and matched as
    a push would, changing nothing (loam.integrations.kindle.check). Exit 0 fine, 3 Kindle's locations aren't loam's,
    4 a page loam can't read, 5 read but not as the fixtures have it; 1 when stdin isn't the extension's file."""
    from loam.integrations import kindle

    return kindle.check(conn, sys.stdin.read(), lambda line: print(line, flush=True))


# --- loam github act-check: what only GitHub can say about writes (ADR 0063 part 4, scripts/github-act-check.sh) ----------

ACT_CHECK_REPO = "loam-act-check"  # the one repository the check writes to: public, the account's own, made once by the owner
ACT_CHECK_ISSUE = "loam act-check"  # its one issue, made by the first run and kept (closed) for the next
ACT_CHECK_LABEL = "loam act/check é"  # a space, a / and an accent
CROSS_REFERENCE_WAIT = 5  # times it looks at the pull request's timeline for the cross-reference, 2 s apart


def github_act_check(conn: sqlite3.Connection, settings: Settings, login: str | None, out=print, *, transport=None,
                     pause=lambda: time.sleep(2)) -> int:
    """What GitHub does with loam's writes that no fake can say (ADR 0063 part 4, "Checked by hand"), on the account's
    public `loam-act-check` with one open pull request of two commits, which the owner makes once. Its own fixed list of
    requests (`ok`), not github.allowed, each on that one repository or the token's own user; from the command line only,
    no agent reaches it. Each check prints what GitHub did and PASS, FAIL or NOT SEEN, under the pull request it's for
    (4c, 4d, 4e, 4a). It cleans up what it made: its comments, labels and line comments; the issue it keeps (closed, for
    the next run) and its reviews (GitHub keeps a submitted review: their text says so). Never prints the token. Exit 1
    on any FAIL, or when the repository or its pull request isn't there yet (it says how to make them)."""
    from urllib.parse import quote

    from loam.integrations import core, engine, github

    accounts = conn.execute("SELECT * FROM integration WHERE kind = 'github' ORDER BY id").fetchall()
    found = [a for a in accounts if login is None or json.loads(a["config_json"]).get("login", "").casefold() == login.casefold()]
    if len(found) != 1:
        names = ", ".join(json.loads(a["config_json"]).get("login", "?") for a in accounts) or "none yet"
        out(f"error: {'which GitHub account? loam has ' + names if login is None else f'no GitHub account {login} in loam (it has {names})'}")
        return 1
    integration = found[0]
    login = json.loads(integration["config_json"])["login"]
    env = engine.Env(settings, secrets.SecretStore(settings), transport)
    ctx = engine.make_ctx(env, integration, [])
    results: list[str] = []
    made: list[tuple[str, str]] = []  # what to clean up: (method, path), newest last
    try:
        token = ctx.secrets.get("token")
    except secrets.SecretError as exc:
        out(f"error: {secrets.scrub(str(exc))}")
        return 1
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": github.VERSION}
    name = f"{login}/{ACT_CHECK_REPO}"
    rid: list[str] = []  # the repository's id, once GitHub gave it

    def ok(method: str, path: str) -> bool:
        """The check's own list: the token's user, its repositories (for a fork), and loam-act-check by name or by id."""
        repo = rf"/repos/{re.escape(name)}(/.*)?" if not rid else rf"(/repos/{re.escape(name)}|/repositories/{rid[0]})(/.*)?"
        bare = path.split("?")[0]
        if httpx.URL(github.API + bare).raw_path != bare.encode():  # what's checked is what's sent: no dot segment, no escape
            return False
        return (method, bare) in (("GET", "/user"), ("GET", "/user/repos")) or re.fullmatch(repo, bare, re.I) is not None

    def call(method: str, path: str, body: dict | None = None) -> httpx.Response:
        if not ok(method, path):
            raise RuntimeError(f"the check asked for {method} {path}, which isn't on its list")  # a bug: never sent
        return ctx.http.request(method, f"{github.API}{path}", headers=headers | ({"Content-Type": "application/json"} if body is not None else {}),
                                content=json.dumps(body) if body is not None else None, own=(401, 403, 429), redirects=False)

    def said(res: httpx.Response) -> str:
        try:
            message = res.json().get("message") if res.content else None
        except (ValueError, AttributeError):
            message = None
        return f"HTTP {res.status_code}" + (f", {message!r}" if isinstance(message, str) else "")

    def report(part: str, verdict: str, what: str) -> None:
        results.append(verdict)
        out(f"{verdict:<8} {part}: {what}")

    try:
        me = call("GET", "/user")
        if me.status_code != 200 or str(me.json().get("login", "")).casefold() != login.casefold():
            out(f"error: the token isn't {login}'s ({said(me)}): store {login}'s with scripts/github-token.sh --yes {login}")
            return 1
        repo = call("GET", f"/repos/{name}")
        if repo.status_code == 404:
            out(f"error: {name} isn't there. Make it once on github.com: a new public repository {ACT_CHECK_REPO} in {login}'s"
                " account, with a README; then a branch with two commits, each changing a few lines of one file (adding and"
                " removing some), and an open pull request of it (docs/OPERATIONS.md R5)")
            return 1
        repo_json = repo.json()
        if repo.status_code != 200 or repo_json.get("private") is not False or str(repo_json.get("owner", {}).get("login", "")).casefold() != login.casefold():
            out(f"error: {name} must be a public repository of {login}'s own ({said(repo)}); the check writes nowhere else")
            return 1
        rid.append(str(int(repo_json["id"])))
        under = f"/repositories/{rid[0]}"
        pulls = [p for p in call("GET", f"/repos/{name}/pulls?state=open&per_page=30").json() if isinstance(p, dict)]
        pull = next((n for n in (int(p["number"]) for p in pulls) if call("GET", f"{under}/pulls/{n}").json().get("commits") == 2), None)
        if pull is None:
            out(f"error: {name} has no open pull request of two commits. Make one once: a branch with two commits, each changing a"
                " few lines of one file (adding and removing some), and open a pull request of it (docs/OPERATIONS.md R5)")
            return 1
        out(f"{name}, pull request #{pull}, as {login}")

        # --- 4c: a comment --------------------------------------------------------------------------------------------
        res = call("POST", f"{under}/issues/{pull}/comments", {"body": "loam's check by hand (scripts/github-act-check.sh): a comment by id"})
        if res.status_code == 201:
            made.append(("DELETE", f"{under}/issues/comments/{int(res.json()['id'])}"))
        report("4c", "PASS" if res.status_code == 201 else "FAIL", f"a comment under /repositories/{{id}}: {said(res)}, no redirect followed")
        res = call("GET", f"{under}/hooks")
        header = res.headers.get("x-accepted-github-permissions")
        report("4c", "PASS" if res.status_code == 403 and header else "NOT SEEN" if res.status_code == 200 else "FAIL",
               f"a 403 for a permission the token lacks (its webhooks): {said(res)}, X-Accepted-GitHub-Permissions: {header!r}")
        issues = call("GET", f"/repos/{name}/issues?state=all&creator={login}&per_page=100").json()
        issue = next((int(i["number"]) for i in issues if isinstance(i, dict) and i.get("title") == ACT_CHECK_ISSUE and not i.get("pull_request")), None)
        if issue is None:
            res = call("POST", f"{under}/issues", {"title": ACT_CHECK_ISSUE, "body": "loam's check by hand comments and labels here (scripts/github-act-check.sh)."})
            issue = int(res.json()["number"])
            call("PATCH", f"{under}/issues/{issue}", {"state": "closed"})
        unlock = ("DELETE", f"{under}/issues/{issue}/lock")
        locked = call("PUT", f"{under}/issues/{issue}/lock", {})
        made.append(unlock)
        res = call("POST", f"{under}/issues/{issue}/comments", {"body": "loam's check by hand: a comment on a locked conversation"})
        if res.status_code == 201:
            made.append(("DELETE", f"{under}/issues/comments/{int(res.json()['id'])}"))
        # Informational: a locked conversation refuses only someone without write access, and the account owns the repository.
        report("4c", "PASS", f"a comment on a locked conversation (locking it: HTTP {locked.status_code}):"
               f" {'taken, as GitHub lets whoever has write access' if res.status_code == 201 else 'refused'} ({said(res)},"
               f" X-Accepted-GitHub-Permissions: {res.headers.get('x-accepted-github-permissions')!r})")
        unlocked = call(*unlock)  # unlocked again before the cross-reference; a failed unlock is tried again at the end
        if 200 <= unlocked.status_code < 300:
            made.remove(unlock)
        else:
            out(f"warning: unlocking #{issue} answered {said(unlocked)}: loam tries again at the end")
        res = call("POST", f"{under}/issues/{issue}/comments", {"body": f"loam's check by hand: a reference to {name}#{pull}"})
        if res.status_code == 201:
            made.append(("DELETE", f"{under}/issues/comments/{int(res.json()['id'])}"))
        seen = False
        for _ in range(CROSS_REFERENCE_WAIT if res.status_code == 201 else 0):
            events = call("GET", f"/repos/{name}/issues/{pull}/timeline?per_page=100").json()
            seen = any(isinstance(e, dict) and e.get("event") == "cross-referenced" and e.get("source", {}).get("issue", {}).get("number") == issue
                       for e in events)
            if seen:
                break
            pause()
        report("4c", "PASS" if seen else "NOT SEEN", f"a comment naming {name}#{pull} on #{issue}: {said(res)};"
               f" {'a cross-reference on' if seen else 'no cross-reference on'} the pull request's timeline")

        # --- 4d: labels -----------------------------------------------------------------------------------------------
        missing = f"loam-act-check-missing-{int(time.time())}"
        res = call("POST", f"{under}/issues/{issue}/labels", {"labels": [missing]})
        exists = call("GET", f"{under}/labels/{missing}").status_code == 200
        if exists:
            made.append(("DELETE", f"/repos/{name}/labels/{missing}"))
        report("4d", "PASS", f"adding a label that doesn't exist: {said(res)}; GitHub {'created it' if exists else 'did not create it'}")
        coded = quote(ACT_CHECK_LABEL, safe="")
        call("POST", f"/repos/{name}/labels", {"name": ACT_CHECK_LABEL, "color": "ededed"})
        made.append(("DELETE", f"/repos/{name}/labels/{coded}"))
        by_name = call("GET", f"{under}/labels/{coded}")
        call("POST", f"{under}/issues/{issue}/labels", {"labels": [ACT_CHECK_LABEL]})
        removed = call("DELETE", f"{under}/issues/{issue}/labels/{coded}")
        left = [x.get("name") for x in call("GET", f"{under}/issues/{issue}").json().get("labels", []) if isinstance(x, dict)]
        report("4d", "PASS" if by_name.status_code == 200 and removed.status_code == 200 and ACT_CHECK_LABEL not in left else "FAIL",
               f"the label {ACT_CHECK_LABEL!r} as {coded}: found {said(by_name)}, removed {said(removed)}")

        # --- 4e: reviews ----------------------------------------------------------------------------------------------
        head = call("GET", f"{under}/pulls/{pull}").json()["head"]["sha"]
        first = call("GET", f"{under}/pulls/{pull}/commits").json()[0]["sha"]
        files = [f for f in call("GET", f"{under}/pulls/{pull}/files").json() if isinstance(f, dict) and f.get("patch")]
        lines = _patch_lines(files[0]["patch"]) if files else {"RIGHT": [], "LEFT": []}
        comments = ([{"path": files[0]["filename"], "line": lines["RIGHT"][0], "side": "RIGHT", "body": "loam's check: a RIGHT line"}] if lines["RIGHT"] else []) \
            + ([{"path": files[0]["filename"], "line": lines["LEFT"][0], "side": "LEFT", "body": "loam's check: a LEFT line"}] if lines["LEFT"] else []) \
            + ([{"path": files[0]["filename"], "start_line": lines["RIGHT"][0], "start_side": "RIGHT", "line": lines["RIGHT"][1], "side": "RIGHT",
                 "body": "loam's check: a range"}] if len(lines["RIGHT"]) > 1 else [])
        for sha, what in ((head, "the head"), (first, "its first commit, not the head")):
            res = call("POST", f"{under}/pulls/{pull}/reviews", {"commit_id": sha, "event": "COMMENT", "body": f"loam's check by hand: a review of {what}",
                                                                 "comments": comments if sha == head else comments[:1]})
            review = int(res.json()["id"]) if res.status_code == 200 else None
            left = call("GET", f"{under}/pulls/{pull}/reviews/{review}/comments").json() if review else []
            outdated = [c for c in left if isinstance(c, dict) and c.get("position") is None]
            for c in left:
                call("DELETE", f"{under}/pulls/comments/{int(c['id'])}")
            if review:
                call("PUT", f"{under}/pulls/{pull}/reviews/{review}", {"body": "loam's check by hand (its line comments deleted; GitHub keeps a submitted review)"})
            if sha == head:
                sides = ", ".join(c.get("start_side", "") and "a range" or c["side"] for c in comments) or "none: no line the patch adds or removes"
                report("4e", "PASS" if res.status_code == 200 and len(comments) == 3 else "NOT SEEN" if res.status_code == 200 else "FAIL",
                       f"a COMMENT review with line comments ({sides}) with Pull requests: write and no Contents: {said(res)}")
            else:
                verdict = "refused" if res.status_code != 200 else "taken, marked outdated" if outdated else "taken"
                report("4e", "PASS", f"a review of the first commit, not the head: {verdict} ({said(res)})")

        # --- 4a: a private fork -----------------------------------------------------------------------------------------
        forks = [r.get("full_name") for r in call("GET", "/user/repos?visibility=private&per_page=100").json() if isinstance(r, dict) and r.get("fork") is True]
        report("4a", "PASS" if forks else "NOT SEEN", f"a private fork the token sees reports fork: true ({forks[0]})" if forks
               else "no private fork the token sees on its first page: that stays unchecked")
        report("4c", "NOT SEEN", "the secondary rate limit on writes isn't checked: some 80 writes a minute, which GitHub may count as abuse")
    except (core.IntegrationError, secrets.SecretError, ValueError, KeyError, IndexError, TypeError) as exc:
        out(f"error: {secrets.scrub(str(exc)) or type(exc).__name__}: stopped there")
        results.append("FAIL")
    finally:
        for method, path in reversed(made):
            try:
                answer = call(method, path)
                if not 200 <= answer.status_code < 300:
                    out(f"warning: couldn't clean up {path}: {said(answer)}")
            except (core.IntegrationError, RuntimeError) as exc:
                out(f"warning: couldn't clean up {path}: {secrets.scrub(str(exc))}")
    out("done: " + ", ".join(f"{results.count(v)} {v.lower()}" for v in ("PASS", "FAIL", "NOT SEEN")))
    return 1 if "FAIL" in results else 0


def _patch_lines(patch: str) -> dict[str, list[int]]:
    """The lines a file's patch adds (RIGHT, by the new file's numbers) and removes (LEFT, the old's)."""
    out: dict[str, list[int]] = {"RIGHT": [], "LEFT": []}
    old = new = 0
    for line in patch.splitlines():
        if m := re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)", line):
            old, new = int(m[1]), int(m[2])
        elif line.startswith("+"):
            out["RIGHT"].append(new)
            new += 1
        elif line.startswith("-"):
            out["LEFT"].append(old)
            old += 1
        else:
            old, new = old + 1, new + 1
    return out


def _cmd_integration(conn: sqlite3.Connection, settings: Settings, args: argparse.Namespace) -> int:
    if args.integration_command == "check":
        return integration_check(conn, settings, args.id)
    if args.integration_command == "add-kindle":
        return kindle_add(conn)
    if args.integration_command == "add-vault":
        return vault_add(conn, settings, args)
    if args.integration_command == "add-mattermost":
        return mattermost_add(conn, settings, args)
    if args.integration_command == "add-granola":
        from loam import granola
        from loam.errors import Invalid

        try:
            row, what = granola.add(conn, args.sync_at, args.vault)
        except (Invalid, NotFound) as exc:
            print(f"loam: {exc}", file=sys.stderr)
            return 1
        config = json.loads(row["config_json"])
        target = conn.execute("SELECT name FROM integration WHERE id = ? AND kind = 'vault'", (config.get("vault_id"),)).fetchone()
        print(f"{row['id']}\t{what}\t{config['sync_at']}\t{f'{target[0]}/' + config.get('folder', 'Transcripts') if target else '-'}")
        return 0
    from loam.integrations import store

    for row in store.list_integrations(conn):
        print(json.dumps({k: row[k] for k in ("id", "kind", "name", "permission", "enabled", "health", "last_success_at", "last_error")}))
    return 0


COMMANDS = {
    "setup-link": (_cmd_setup_link, "print a fresh setup link for the first run, in place of any before it (no account yet)"),
    "reset-password": (_cmd_reset_password, "set a new password (revokes all sessions)"),
    "reset-totp": (_cmd_reset_totp, "enrol a new authenticator (revokes all sessions)"),
    "unlock": (_cmd_unlock, "clear login lockouts"),
    "backup": (_cmd_backup, "copy the database to PATH and check the copy (safe while loam runs)"),
    "restore": (_cmd_restore, "replace the data with the backup at PATH (restart loam afterwards); --offline only with loam stopped. Exit"
                " 3: the backup was refused (not loam's, damaged, or from a newer loam), nothing changed; 1: the restore failed"),
    "update-take": (_cmd_update_take, "the host's update watcher looked (ADR 0070): take the update About's button asked for and"
                                      " print its version, YYYY.MM.N, or nothing when none waits"),
    "update-status": (_cmd_update_status, "show TEXT in Settings → About as the update's status, in place of the one before"),
    "export": (_cmd_export, "print goals, occurrences, tags, comments and attachments (not their content) as JSON"),
    "attachments-check": (_cmd_attachments_check, "list each attachment whose file is missing or doesn't match its sha256"),
    "attachment-put": (_cmd_attachment_put, "put back attachment ID's file from stdin, if its sha256 matches"),
    "attachments-cleanup": (_cmd_attachments_cleanup, "delete the files no attachment refers to (older than an hour)"),
    "drill-attachment": (_cmd_drill_attachment, "add a test attachment for the restore drill; print its id"),
    "drill-notes": (_cmd_drill_notes, "the restore drill on the notes kept in loam, one STEP of it; prints nothing when there are none"),
    "agents": (_cmd_agents, "every agent: id, name and state, tab-separated"),
    "desk-editor": (_cmd_desk_editor, "the Desk editor, the agent that builds the Desk's pages, or that none is picked"),
    "chief-of-staff": (_cmd_chief_of_staff, "your chief of staff, the agent the souls' {{chief_of_staff}} names, or that none is picked"),
    "run-now": (_cmd_run_now, "press Run now for the agent with this id (from `loam agents`)"),
    "orchestrator-token": (_cmd_orchestrator_token, "issue an orchestrator token and print it (shown once)"),
    "runs": (_cmd_runs, "the agent's latest runs, newest first, one JSON object per line"),
    "briefing-task": (_cmd_briefing_task, "give the agent with this name the daily briefing as a task every day at 07:00;"
                                           " say what it still lacks to send one (exit 2)"),
    "briefing-now": (_cmd_briefing_now, "give the agent with this name today's briefing as a task now; print the task's id"),
    "main-address": (_cmd_main_address, "make this one of your own email addresses your main one: the daily briefing goes there only"),
    "briefings": (_cmd_briefings, "the newest daily briefings: id, date, what became of it, when, agent id, tab-separated"),
    "memory-review-task": (_cmd_memory_review_task, "give the agent with this name the nightly review of USER.md as a task, an hour"
                                                    " after the nightly dream; say what it still lacks for the review (exit 2)"),
    "runner-check-agent": (_cmd_runner_check_agent, "create or reset the harmless agent runner-check with a new test task;"
                                                     " print its id, the task's code word, the word its skill adds and the hash its"
                                                     " skill's script prints, tab-separated"),
    "runner-check-clear": (_cmd_runner_check_clear, "delete runner-check's test tasks"),
    "openai-login": (_cmd_openai_login, "sign loam in to your ChatGPT subscription for OpenCode agents (device code)"),
    "openai-reach": (_cmd_openai_reach, "whether a run's ChatGPT access token also opens your conversation history,"
                                         " shared links or profile (statuses only)"),
    "openai-models": (_cmd_openai_models, "the models your ChatGPT account offers in Codex, one per line, its default first"),
    "granola-login": (_cmd_granola_login, "sign loam in to Granola: open the address it prints; then the Granola source is on"),
    "outlook-mail-login": (_cmd_outlook_mail_login, "sign loam in to Microsoft for the Outlook.com account with this id (device"
                                                    " code): open the address it prints and enter the code"),
    "skill-import": (_cmd_skill_import, "import the skill in the tar on stdin as its next version (scripts/skill-import.sh)"),
    "skills": (_cmd_skills, "every skill: id, name, latest version, files, bytes and whether it has scripts, tab-separated"),
    "skills-check": (_cmd_skills_check, "list each skill file whose bytes don't match its sha256"),
    "kindle-check": (_cmd_kindle_check, "read the Kindle extension's saved check on stdin as a push would, changing nothing"
                                        " (scripts/kindle-extension.sh --check, docs/OPERATIONS.md J11)"),
    "snipd-login": (_cmd_snipd_login, "sign loam in to Snipd: open the address it prints; then the Snipd source is on"
                                      " (scripts/snipd-login.sh, docs/OPERATIONS.md J12)"),
    "snipd-check": (_cmd_snipd_check, "what Snipd's API answers that ADR 0036 left to check live: counts and forms only"
                                      " (scripts/snipd-check.sh, docs/OPERATIONS.md J12)"),
    "link-reading": (_cmd_link_reading, "list the notes that cite a document of your library by its title, writing nothing;"
                                        " with --record, record the links of the list you were shown"
                                        " (scripts/link-reading-sources.sh, docs/OPERATIONS.md J13)"),
}
PATHS = {"backup": "where to write the copy, e.g. /data/backup/loam.db", "restore": "a file made by `loam backup` (with --offline,"
         " - reads it from stdin)",
         "run-now": "the agent's id, as `loam agents` lists it", "runs": "the agent's id, as `loam agents` lists it",
         "drill-notes": "add a test note, lose the notes' folder, check the restore brought both back, or end it",
         "attachment-put": "the attachment's id", "update-status": "one line of plain text, e.g. 'Backing up loam'",
         "briefing-task": "the agent's name, e.g. assistant", "briefing-now": "the agent's name, e.g. assistant",
         "memory-review-task": "the agent's name, e.g. assistant",
         "main-address": "one of your own email addresses, e.g. you@example.org"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="loam", description="loam owner commands")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (_, help_text) in COMMANDS.items():
        command = commands.add_parser(name, help=help_text)
        if name in PATHS:
            command.add_argument("path", help=PATHS[name])
        if name == "memory-review-task":
            command.add_argument("--at", type=_hhmm, help="its time, HH:MM in loam's timezone (an hour after the nightly dream)")
            command.add_argument("--plan", action="store_true", help="only say what it would do: the task's time, or the one it has")
        if name == "attachments-cleanup":
            command.add_argument("--dry-run", action="store_true", help="only list them")
        if name == "restore":
            command.add_argument("--offline", action="store_true", help="only with loam stopped (from a throwaway container on"
                                 " its volume): restore into a database of its own, keep the one it replaces as"
                                 " loam-before-restore-<time>.db (loam-damaged-<time>.db* if it isn't whole), rename the"
                                 " restored one into place and print where it kept the one before (nothing when there was"
                                 " none). It stops, changing nothing, while another connection holds a loam.db that opens (loam"
                                 " still running). Exit 3: the backup was refused, nothing changed; 1: the restore failed")
        if name in ("openai-login", "granola-login", "outlook-mail-login", "snipd-login"):
            command.add_argument("--check", action="store_true", help="only say whether loam holds a login")
        if name == "snipd-login":
            command.add_argument("--probe", action="store_true", help="then say what the pairing showed (docs/OPERATIONS.md J12's live checks)")
        if name == "link-reading":  # the script's own: it asks you first
            command.add_argument("--record", metavar="FINGERPRINT", default=None, help="record the list you were shown, by its fingerprint")
            command.add_argument("--leave-out", type=_numbers, default=None, help="only with --record: the numbers not to record, e.g. 3,7")
        if name == "snipd-check":
            command.add_argument("--mark", default=None, help="the high-water mark a run before printed: did it move since?")
        if name == "outlook-mail-login":
            command.add_argument("id", type=int, nargs="?", help="the account's id, as --list shows it")
            command.add_argument("--list", action="store_true", help="the Outlook.com accounts: id, name, address, signed in or not")
        if name.startswith("runner-check-"):
            command.add_argument("--runtime", choices=sorted(bundle.TEMPLATES), default="claude-code", help="whose check agent")
            command.add_argument("--provider", choices=sorted(providers.KEYED), default="", help="its API key's provider, instead of a subscription")
        if name == "runner-check-agent":
            command.add_argument("--model", default="", help="the model it runs on (OpenCode's has none of its own)")
        if name == "skill-import":
            command.add_argument("--dry-run", action="store_true", help="only say what importing it would do, with its diff")
            command.add_argument("--summary", action="store_true", help="one line instead: name, latest version and what it would be")
            command.add_argument("--base", type=int, default=None, help="refuse it unless the latest version is still N (0: none)")
    integration = commands.add_parser("integration", help="inspect integrations (counts only, never contents)")
    sub = integration.add_subparsers(dest="integration_command", required=True)
    sub.add_parser("list", help="every integration with its health")
    check = sub.add_parser("check", help="fetch the live feed and print structural counts")
    check.add_argument("id", type=int, help="the integration's id (shown in Settings → Sources)")
    meetings = sub.add_parser("add-granola", help="add the Granola source, or bring it up to date; print its id, what changed, its"
                                                  " time and where its meetings are filed (-: nowhere yet), tab-separated"
                                                  " (loam granola-login signs in)")
    meetings.add_argument("--sync-at", default=None, help="when it syncs each day, local time (HH:MM); default 19:30 for a new one,"
                                                          " an existing one's left as it is")
    meetings.add_argument("--vault", type=int, default=None, help="the vault its meetings are filed into, by id; default: where they"
                                                                   " went (nowhere for a new one)")
    sub.add_parser("add-kindle", help="add Kindle if there's none and switch it on; mint a push token for one browser's extension;"
                                      " print its id, what changed and the token, tab-separated (scripts/kindle-extension.sh)")
    vault = sub.add_parser("add-vault", help="add a git repository of Markdown notes, or change the one with this address; print its id")
    vault.add_argument("name", help="its name in Settings → Sources, e.g. Personal")
    vault.add_argument("--url", required=True, help="the repository's https address, e.g. https://github.com/you/notes.git")
    vault.add_argument("--tag", default=None, help="the planner's tag that is its scope, e.g. personal (none: no scope of its own)")
    vault.add_argument("--token-ref", required=True, help="the secret's name in Infisical or .env, e.g. VAULT_PERSONAL_TOKEN")
    vault.add_argument("--branch", default="", help="the branch (default: the repository's default)")
    vault.add_argument("--hidden", action="append", default=[], help="a path no agent is ever served (repeat for more): added to"
                                                                     " the vault's own, which only Settings removes")
    vault.add_argument("--append-only", action="append", default=[], help="a note a write may only add to the end of (repeat):"
                                                                           " added to the vault's own, which only Settings removes")
    vault.add_argument("--level", choices=levels.LEVELS, default=None, help="its level (ADR 0066): standard, restricted or private"
                                                                          " (default: the one it has, or restricted for a new one)")
    chat = sub.add_parser("add-mattermost", help="add an agent's own Mattermost account, or change the one it has: switched on,"
                                                 " you one of its addresses, the agent granted Send; print its id, what changed and"
                                                 " what Test found, tab-separated")
    chat.add_argument("agent", help="the agent whose bot account it is, e.g. assistant")
    chat.add_argument("--url", required=True, help="the server, e.g. https://most.example.org")
    chat.add_argument("--token-ref", required=True, help="the token's name in Infisical or .env, e.g. MATTERMOST_ASSISTANT_TOKEN")
    chat.add_argument("--you", required=True, help="your own Mattermost username, e.g. owner")
    hub = commands.add_parser("github", help="check what GitHub does with loam's writes, by hand (docs/OPERATIONS.md R5)")
    hub_commands = hub.add_subparsers(dest="github_command", required=True)
    hub_commands.add_parser("act-check", help="on the account's public loam-act-check, with its own fixed requests: what GitHub does"
                                              " with a comment, a missing permission, a locked conversation, a reference, labels and"
                                              " reviews; PASS, FAIL or NOT SEEN each; cleans up (scripts/github-act-check.sh)").add_argument(
        "login", nargs="?", default=None, help="the GitHub account, e.g. octo-owner (only one in loam: that one)")
    remembering = commands.add_parser("memory", help="check agent memory against your Honcho")
    memory_commands = remembering.add_subparsers(dest="memory_command", required=True)
    memory_commands.add_parser("check", help="one run of a temporary test agent remembers, recalls and deletes memories through"
                                             " loam, then what else your Honcho offers (docs/OPERATIONS.md L2)")
    memory_commands.add_parser("export", help="every memory in Honcho and those waiting in loam, by agent, source and text,"
                                              " those above standard marked, on stdout; read-only (docs/OPERATIONS.md L3)").add_argument(
        "--format", choices=("json", "csv"), default="json", help="JSON (default) or CSV")
    memory_commands.add_parser("eval", help="ask the questions in the JSON on stdin through recall and Honcho's chat; a tar of"
                                            " the answers to score by hand on stdout (scripts/memory-eval.sh)")
    backfill = memory_commands.add_parser("backfill", help="send your words loam still holds that reached an agent and aren't in"
                                                         " memory yet, as if written today, oldest first (docs/OPERATIONS.md L14)")
    backfill.add_argument("--dry-run", action="store_true", help="only count them, by source and month; write nothing")
    backfill.add_argument("--since", type=month, default=None, help="only those from this month on, YYYY-MM, loam's timezone")
    usage = memory_commands.add_parser("usage", help="how often each agent's runs called memory, by trigger, from loam's own"
                                                     " records; read-only, Honcho not asked (docs/OPERATIONS.md L15)")
    usage.add_argument("--days", type=days, default=USAGE_DAYS, help=f"the runs started in the last N days (default {USAGE_DAYS})")
    usage.add_argument("--format", choices=("text", "json"), default="text", help="a table (default) or JSON")
    args = parser.parse_args(argv)

    secrets.install_redaction()
    if args.command == "restore" and args.offline:  # before any connection: loam.db may be damaged, or open elsewhere
        return offline_restore.main([args.path])
    try:
        settings = Settings.from_env()  # a LOAM_TIMEZONE or LOAM_PUBLIC_URL that isn't one: said, not a traceback
        with closing(db.connect(settings.db_path)) as conn:
            db.migrate(conn)
            instance.settle(conn, settings.public_url)
            instance.load_timezone(conn, settings)  # the clock of a run now or a task's setup is the server's
            if args.command == "integration":
                return _cmd_integration(conn, settings, args)
            if args.command == "github":
                return github_act_check(conn, settings, args.login)
            if args.command == "memory" and args.memory_command == "export":
                return memory_export(conn, settings, args.format)
            if args.command == "memory" and args.memory_command == "backfill":
                return memory_backfill(conn, settings, args.since, args.dry_run)
            if args.command == "memory" and args.memory_command == "usage":
                return memory_usage(conn, settings, args.days, args.format)
            if args.command == "memory" and args.memory_command == "eval":
                return memory_eval(conn, settings, sys.stdin.read())
            if args.command == "memory":
                return memory_check(conn, settings)
            return COMMANDS[args.command][0](conn, settings, args)
    except (ValueError, LookupError, RuntimeError, OSError, sqlite3.Error) as exc:
        print(f"loam: {secrets.scrub(str(exc))}", file=sys.stderr)
        return offline_restore.REFUSED if isinstance(exc, Refused) else 1


if __name__ == "__main__":
    sys.exit(main())
