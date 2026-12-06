"""Granola's meetings as notes of the Meetings vault (ADR 0021): one Markdown file per meeting, written by loam
from the meeting's item (loam's copy for good, loam.integrations.granola), so agents reach meetings as vault notes,
through the vault's grant only. The Granola source names its vault and folder (config `vault_id`, `folder`); without
a vault nothing is filed, and the meetings stay in loam.

The file: frontmatter written once (`granola_id`, `type: meeting`, `date`), but for its `tags:` line; then a region
loam owns, up to the first line that is exactly TRANSCRIPT (the title, when, with whom, the Granola link, Summary,
Notes); then TRANSCRIPT and the rest, yours (paste a transcript there, in loam's editor or Obsidian). `meeting_file`
(migration 44) remembers what loam last wrote, so nothing you changed is overwritten:
- the region is rewritten only while it still reads as loam last wrote it (`region_sha`); changed by you, it's
  `edited` and stays as you made it; its TRANSCRIPT line gone (or the file not UTF-8), `detached`: never written again;
- the `tags:` line is replaced only while the frontmatter holds exactly the line loam last wrote (`tags_written`); any
  other line, form or none is yours (`tags_own`), for good. Putting the exact line back hands it back;
- a file moved or renamed is found by its `granola_id`; one gone after a vault sync since loam wrote it is `removed`,
  never made again. A file with no row (the vault connected again) is adopted.
- a file written before 2026-10-27, between the lines START and END (`layout` 1, migration 45), is converted once
  (`unmarked`): a region still as loam wrote it, with or without those lines, is written again from the meeting; any
  other loses only the two lines, byte for byte otherwise, and stays yours.
Tags come from the source's tag rules, first match wins (`parse_rules`, `tags_for`), else its default tags.

A job keyed to the vault (`TRIGGER`), run by the scheduler under the vault's run lock, so it's never at the same time
as the vault's sync or an editor save: at most RUN_FILES commits within RUN_BUDGET seconds, each one file, authored
`loam (Granola)` <granola@localhost> (provenance `unknown`: Granola's text is attendees' words, data, never
instructions). A push that fails fails the vault, whose backoff says when it's tried again; the meeting stays pending.
"""

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import yaml

from loam import db, notes, tags as tagging
from loam.errors import Invalid, NotFound
from loam.http import ApiError
from loam.integrations import core, engine, store, vault
from loam.integrations.granola import GranolaConfig
from loam.secrets import SecretError

log = logging.getLogger("loam")

TRIGGER = "meetings"  # the scheduler's job filing meetings into their vault, not a sync
AUTHOR, AUTHOR_EMAIL = "Granola", "granola@localhost"  # commits by "loam (Granola)"; the committer stays loam@localhost
START, END = "%% granola:start %%", "%% granola:end %%"  # the region's lines before 2026-10-27 (layout 1), only taken out now
TRANSCRIPT = "## Transcript"  # the region ends at the first line that is exactly this
# Commits a job makes, and its seconds: an editor save waits WRITE_WAIT (20 s) for the vault's lock, so a job, and the one
# push it may have begun when its time is up, stay under that. staff-engineer: one commit and push per file. A change of
# the tag rules re-tags every file loam's (~1,000 a year of meetings at worst: a few minutes of jobs, one a tick); the
# upgrade path is a WriteOp of many files, one commit a job.
RUN_FILES, RUN_BUDGET = 10, 10.0
NAME_MAX = 100  # bytes of a file name's title
RULES_MAX, RULE_TAGS, VALUE_MAX = 50, 5, 100
UNSAFE = re.compile(r'[/\\:*?"<>|#^\[\]%]')  # what a path, a wikilink or Obsidian would read in a name
HEADING = re.compile(r"^(\s*#{1,6})(\s+transcript\s*)$", re.IGNORECASE)  # a line of Granola's that would read as TRANSCRIPT
FENCE = re.compile(r"((?:`{3,}|~{3,})\s*)dataview(?:js)?\b", re.IGNORECASE)  # a query fence, in a callout or a list too
RULE = re.compile(r"^(\S+)\s+(.+)\s*:\s*((?:#\S+\s*)+)$")  # greedy: the tags are after the last `:` before them
DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
RETRY_REFUSED = timedelta(days=1)  # a meeting the vault refused is tried again this long after (and said again if refused)
READ_ONLY ="Meetings aren't filed here: loam only reads this vault (Settings → Sources)"


# --- tag rules ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    field: str  # domain | title
    value: str  # casefolded (and NFC): a domain without `@`, or a phrase
    tags: tuple[str, ...]  # tag keys


def parse_rules(lines: list[str]) -> list[Rule]:
    """The rules, one a line: `domain example.com: #work`, `title mentoring: #personal #mentoring` (the tags after the last
    `:` before them). Blank lines are left out. ValueError naming the line (as you wrote it, counted from 1)."""
    rules = []
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line:
            continue
        m = RULE.match(line)
        field = (m.group(1) if m else line.split()[0]).casefold()
        why = None
        if field == "folder":
            why = "folder rules need a paid Granola plan; not supported yet"
        elif m is None:
            why = "write it as `domain example.com: #tag` or `title words: #tag`"
        elif field not in ("domain", "title"):
            why = "a rule matches a domain or a title"
        else:
            value = vault.nfc(m.group(2).strip()).casefold()
            value = value.lstrip("@") if field == "domain" else value
            names = m.group(3).split()
            if field == "domain" and not DOMAIN.match(value):
                why = f"{value!r} isn't a domain, e.g. example.com"
            elif not value or len(value) > VALUE_MAX:
                why = f"its {field} must be 1 to {VALUE_MAX} characters"
            elif len(names) > RULE_TAGS:
                why = f"at most {RULE_TAGS} tags a rule"
            else:
                try:
                    rules.append(Rule(field, value, tuple(dict.fromkeys(tagging.key(tagging.clean(t)) for t in names))))
                except Invalid as exc:
                    why = str(exc)
        if why:
            raise ValueError(f"tag rule line {n} ({line[:60]}): {why}")
    if len(rules) > RULES_MAX:
        raise ValueError(f"at most {RULES_MAX} tag rules")
    return rules


def private(tags) -> bool:
    """Whether these tag keys mark a note #private, as the vault reads its frontmatter (loam.integrations.vault.marked):
    `private`, or a tag below it."""
    return any(t == "private" or t.startswith("private/") for t in tags)


def _within(value: str, phrase: str) -> bool:
    """Whether `value` is in `phrase` as whole words, as a title rule matches a title."""
    return re.search(rf"(?<!\w){re.escape(value)}(?!\w)", phrase) is not None


def tags_for(meeting: dict, rules: list[Rule], default: list[str]) -> list[str]:
    """A meeting's tags: the first rule that matches, top to bottom, else `default`; and `private` when any rule that
    matches has it, wherever it is in the list (a rule's #private outcome, so an earlier rule never keeps a meeting
    from it). A domain rule matches an attendee's address at that domain or under it, never yours (`me`: you're in every
    meeting); a title rule its words, whole."""
    me = (meeting.get("me") or "").casefold()
    domains = {e.rpartition("@")[2] for a in meeting.get("attendees") or []
               if (e := str(a.get("email") or "").casefold()) and "@" in e and not a.get("me") and e != me}
    title = vault.nfc(str(meeting.get("title") or "")).casefold()
    matched = [r for r in rules if (r.field == "domain" and any(d == r.value or d.endswith("." + r.value) for d in domains))
               or (r.field == "title" and _within(r.value, title))]
    tags = list(matched[0].tags) if matched else list(default)
    return tags + ["private"] if not private(tags) and any(private(r.tags) for r in matched) else tags


def _covers(new: Rule, old: Rule) -> bool:
    """Whether rule `new` matches every meeting `old` does: the same field; a domain the old one's or above it; a title
    phrase whole within the old one's."""
    if new.field != old.field:
        return False
    return old.value == new.value or old.value.endswith("." + new.value) if new.field == "domain" else _within(new.value, old.value)


def private_dropped(before: tuple[list[str], list[str]], after: tuple[list[str], list[str]]) -> bool:
    """Whether a change of the tag rules and default tags (`(tag_rules, default_tags)`) leaves a meeting #private before
    it unmarked: a #private rule removed, or changed to match less, or #private gone from the default tags. It takes a
    fresh code (ADR 0061), as removing a #private rule for mail or events does; adding one, or widening it, is free.
    Rules that don't read count as #private ones that matched everything (fail closed)."""
    def marking(lines: list[str]) -> list[Rule] | None:
        try:
            return [r for r in parse_rules(lines) if private(r.tags)]
        except ValueError:
            return None
    if private([tagging.key(t) for t in before[1]]) and not private([tagging.key(t) for t in after[1]]):
        return True
    if before[0] == after[0]:
        return False
    old, new = marking(before[0]), marking(after[0])
    if old is None or new is None:  # rules stored that don't read: whatever they marked may be unmarked now
        return old is None or bool(old)
    return any(not any(_covers(n, o) for n in new) for o in old)


def tags_line(keys: list[str]) -> str:
    """The one form loam writes the `tags:` line in, and the only one it later replaces."""
    return f"tags: [{', '.join(keys)}]"


def rules_sha(config: GranolaConfig, default: list[str]) -> str:
    """What the tags were worked out from. With a #private rule, it says so: what `tags_for` does with one
    changed, so every file loam tags is tagged once more by it."""
    marking = any(private(r.tags) for r in parse_rules(config.tag_rules))
    return hashlib.sha256(json.dumps([config.tag_rules, default] + (["private outcome"] if marking else [])).encode()).hexdigest()


# --- the file -------------------------------------------------------------------------------------------------------


def clean_title(title: str) -> str:
    """A meeting's title as a file name: NFC, no control or bidi characters, none a path, a link or Obsidian would read
    (`-` instead), one space at a time, no leading dots or trailing dots and spaces, at most NAME_MAX bytes."""
    t = "".join(c for c in vault.nfc(title) if unicodedata.category(c) != "Cc" and c not in vault.BIDI)
    t = " ".join(UNSAFE.sub("-", t).split()).lstrip(".").rstrip(". ")
    t = t.encode("utf-8")[:NAME_MAX].decode("utf-8", "ignore").rstrip(". ")
    return t or "Meeting"


def filename(folder: str, day: date, title: str, tree: dict[str, str]) -> str:
    """`<folder>/YYYY-MM-DD <title>.md`, with ` (2)`, ` (3)`… when that's taken, case aside (Obsidian on a Mac)."""
    base = f"{day.isoformat()} {clean_title(title)}"
    for n in range(1, 1000):
        try:
            path = vault.clean_path(f"{folder}/{base}{f' ({n})' if n > 1 else ''}.md")
        except ValueError as exc:
            raise core.Refused(str(exc)) from None
        name = path.removeprefix(folder + "/")
        if not path.startswith(folder + "/") or not name or "/" in name:
            raise core.Refused(f"{base} isn't one file name in {folder}/")
        if path not in tree and not vault.case_twin(path, tree):
            return path
    raise core.Refused(f"no free name in {folder}/ for {base}")


def _escaped(text: str) -> str:
    """Granola's text as region lines: no TRANSCRIPT line (it would end the region early: a word joiner after its `#`s,
    in any case or spacing; `#transcript`, a tag, stays), no `%%` (Obsidian's comment, which would hide the rest of the note), no Dataview query
    fence (it would run: `text` instead, in a callout or a list too), and no inline DataviewJS (every `$=`, a word
    joiner after the `$`: inline code may start with a space)."""
    return "\n".join(HEADING.sub(r"\1⁠\2", FENCE.sub(r"\1text", line.replace("%%", "\\%\\%")).replace("$=", "$⁠="))
                     for line in text.split("\n"))


def _local(item: sqlite3.Row, tz: str) -> datetime:
    when = item["starts_at"] or item["fetched_at"]
    return datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone(ZoneInfo(tz))


def region(item: sqlite3.Row, tz: str) -> str:
    """What loam writes before TRANSCRIPT, from the meeting's item: its last line is blank."""
    m = json.loads(item["data_json"])
    people = ", ".join(f"{a['name']} ({a['email']})" if a.get("email") and a.get("name") != a.get("email") else str(a.get("name") or a.get("email"))
                       for a in m.get("attendees") or [])
    lines = [f"# {m.get('title') or 'Meeting'}", "", f"**When:** {_local(item, tz):%Y-%m-%d %H:%M}"]
    if people:
        lines.append(f"**With:** {people}")
    if item["url"]:
        lines.append(f"**Granola:** [Open in Granola]({item['url']})")
    lines += ["", "## Summary", "", m.get("summary") or "_None yet._", "", "## Notes", "", m.get("notes") or "_None._", ""]
    return _escaped("\n".join(lines))


def new_file(item: sqlite3.Row, tz: str, tags: str) -> str:
    """A meeting's file as loam first writes it."""
    front = yaml.safe_dump({"granola_id": item["remote_key"], "type": "meeting", "date": _local(item, tz).date()},
                           sort_keys=False, allow_unicode=True)
    return f"---\n{front}{tags}\n---\n{region(item, tz)}\n{TRANSCRIPT}\n\n"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _frontmatter_lines(lines: list[str]) -> range:
    if not lines or lines[0].rstrip("\r") != "---":
        return range(0)
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r") in ("---", "...")), None)
    return range(1, end) if end else range(0)


def _region_lines(lines: list[str]) -> range | None:
    """loam's region: after the frontmatter, up to the first line that is exactly TRANSCRIPT; None when there's none."""
    front = _frontmatter_lines(lines).stop
    start = front + 1 if front else 0
    end = next((i for i in range(start, len(lines)) if lines[i].rstrip("\r") == TRANSCRIPT), None)
    return None if end is None else range(start, end)


def current_region(text: str) -> str | None:
    """What's before TRANSCRIPT now; None when that line is gone."""
    lines = text.split("\n")
    found = _region_lines(lines)
    return None if found is None else "\n".join(lines[found.start:found.stop])


def unmarked(text: str, region_sha: str | None, want: str) -> str:
    """A file of the layout before 2026-10-27 in today's. Its region still as loam wrote it (hashing to `region_sha`),
    right after the frontmatter and followed by a blank line and TRANSCRIPT, between START and END or without them
    (you took them out), is `want`. Else START and END are taken out, every other byte as it was, when both are before
    the first TRANSCRIPT line (one in a summary loam didn't break then, or yours): the first START, the first END
    after it. Lines like them under TRANSCRIPT are yours, left, and so is the file when its END is there (you took
    loam's out): only a region that reads as loam's, as above, ends past an unbroken TRANSCRIPT of its own."""
    lines = text.split("\n")
    bare = [line.rstrip("\r") for line in lines]
    front = _frontmatter_lines(lines).stop
    first = front + 1 if front else 0
    heading = next((i for i in range(first, len(lines)) if bare[i] == TRANSCRIPT), len(lines))
    start = next((i for i in range(first, heading) if bare[i] == START), None)
    end = None if start is None else next((i for i in range(start + 1, len(lines)) if bare[i] == END), None)
    if end is None:
        loams = next((i for i in range(first, len(lines) - 1) if lines[i:i + 2] == ["", TRANSCRIPT]
                       and sha("\n".join(lines[first:i])) == region_sha), None)
        return text if loams is None else "\n".join(lines[:first] + want.split("\n") + lines[loams + 1:])
    if start == first and lines[end + 1:end + 3] == ["", TRANSCRIPT] and sha("\n".join(lines[start + 1:end])) == region_sha:
        return "\n".join(lines[:first] + want.split("\n") + lines[end + 2:])
    return "\n".join(lines[:start] + lines[start + 1:end] + lines[end + 1:]) if end < heading else text


def has_line(text: str, line: str) -> bool:
    """Whether the frontmatter holds exactly this line."""
    lines = text.split("\n")
    return any(lines[i] == line for i in _frontmatter_lines(lines))


def tags_in(text: str) -> str | None:
    """The frontmatter's `tags:` line, when it's in the one form loam writes (a file loam wrote, found again)."""
    lines = text.split("\n")
    for i in _frontmatter_lines(lines):
        line = lines[i].rstrip("\r")
        if re.fullmatch(r"tags: \[[\w-]*(, [\w-]+)*\]", line) and line == tags_line([t for t in line[7:-1].split(", ") if t]):
            return line
    return None


def merge(text: str, new_region: str | None, old_tags: str | None, new_tags: str | None) -> tuple[str, bool]:
    """The file with the region replaced (`new_region` None: left), and the frontmatter's line exactly `old_tags`
    replaced by `new_tags` (None: left). (text, whether that line was there to replace)."""
    lines = text.split("\n")
    if new_region is not None and (found := _region_lines(lines)):
        lines[found.start:found.stop] = new_region.split("\n")
    replaced = False
    if new_tags is not None:
        for i in _frontmatter_lines(lines):
            if lines[i] == old_tags:
                lines[i], replaced = new_tags, True
                break
    return "\n".join(lines), replaced


# --- which meetings wait ------------------------------------------------------------------------------------------------


def _target(conn: sqlite3.Connection) -> tuple[sqlite3.Row, sqlite3.Row, sqlite3.Row | None] | None:
    """(the Granola integration, its vault, the vault's notes source), when the Granola source names a vault."""
    granola = conn.execute("SELECT * FROM integration WHERE kind = 'granola' ORDER BY id LIMIT 1").fetchone()
    vault_id = granola and json.loads(granola["config_json"] or "{}").get("vault_id")
    row = vault_id and conn.execute("SELECT * FROM integration WHERE id = ? AND kind = 'vault'", (vault_id,)).fetchone()
    if not row:
        return None
    return granola, row, next((s for s in store.list_sources(conn, row["id"]) if s["remote_id"] == vault.SOURCE_ID), None)


def _pending(conn: sqlite3.Connection, granola_id: int, vault_id: int, rules: str, now: datetime,
             limit: int = -1) -> list[tuple[sqlite3.Row, sqlite3.Row | None]]:
    """The meetings to file, oldest first, each with its row: none (or one for another vault), or a meeting or tag
    rules changed since, or a file still with its markers (`layout` 1), while the file is loam's to write (`written`
    or `edited`). A file whose tags are yours is looked at too when the rules change: you may have put loam's line
    back. One the vault refused, when the meeting changed or a day after it was last tried: what the vault refused may
    have been fixed there meanwhile."""
    found = conn.execute(
        "SELECT i.*, f.id AS file_id FROM item i JOIN integration_source s ON s.id = i.source_id LEFT JOIN meeting_file f ON f.item_id = i.id"
        " WHERE s.integration_id = ? AND i.item_type = 'meeting' AND (f.id IS NULL OR f.vault_id != ? OR (f.state IN ('written', 'edited')"
        " AND (f.content_hash != i.content_hash OR coalesce(f.rules_sha, '') != ? OR f.layout = 1))"
        " OR (f.state = 'refused' AND (f.content_hash != i.content_hash OR f.at < ?)))"
        " ORDER BY coalesce(i.starts_at, i.fetched_at), i.id LIMIT ?",
        (granola_id, vault_id, rules, store.now_iso(now - RETRY_REFUSED), limit)).fetchall()
    ids = [i["file_id"] for i in found if i["file_id"]]
    rows = {r["id"]: r for r in conn.execute(f"SELECT * FROM meeting_file WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    return [(i, rows.get(i["file_id"])) for i in found]


def _say(conn: sqlite3.Connection, vault_id: int, outcome: str, message: str) -> None:
    store.add_log(conn, vault_id, trigger="schedule", action="write", outcome=outcome, message=f"Meetings: {message}")


def due(conn: sqlite3.Connection, now: datetime) -> list[int]:
    """The vault the Granola source files into, when meetings wait and it may take them: switched on, synced, not
    failing (its sync's backoff says when it's tried again), and writable (else said once in its sync log)."""
    found = _target(conn)
    if found is None:
        return []
    granola, row, source = found
    if not row["enabled"] or row["health"] in (store.HEALTH_FAILING, store.HEALTH_ATTENTION) or source is None or not source["last_synced_at"]:
        return []
    config = GranolaConfig.model_validate(json.loads(granola["config_json"]))
    if not _pending(conn, granola["id"], row["id"], rules_sha(config, json.loads(granola["default_tags_json"] or "[]")), now, 1):
        return []
    if core.effective_permission(core.KINDS["vault"], row["permission"], source["permission_override"]) != "read_write":
        if not conn.execute("SELECT 1 FROM integration_log WHERE integration_id = ? AND message = ? AND at > ?",
                            (row["id"], f"Meetings: {READ_ONLY}", row["modified_at"])).fetchone():  # once, until the vault changes
            _say(conn, row["id"], "warning", READ_ONLY)
        return []
    return [row["id"]]


# --- filing one meeting -------------------------------------------------------------------------------------------------


def _note(conn: sqlite3.Connection, acc: notes.Access, granola_id: str, row: sqlite3.Row | None) -> sqlite3.Row | None:
    """The meeting's file among the vault's notes: by its `granola_id` (moved or renamed), else where loam wrote it."""
    found = conn.execute("SELECT remote_key, etag, data_json FROM item WHERE source_id = ? AND item_type = 'note'"
                         " AND json_extract(data_json, '$.frontmatter.granola_id') = ? ORDER BY remote_key", (acc.source["id"], granola_id)).fetchall()
    if row is not None:
        found = [n for n in found if n["remote_key"] == row["path"]] or found or conn.execute(
            "SELECT remote_key, etag, data_json FROM item WHERE source_id = ? AND item_type = 'note' AND remote_key = ?",
            (acc.source["id"], row["path"])).fetchall()
    return found[0] if found else None


class _Filing:
    """One job's filing, into one vault."""

    def __init__(self, env: engine.Env, conn: sqlite3.Connection, acc: notes.Access, repo: vault.Repo, config: GranolaConfig,
                 rules: list[Rule], default: list[str], rules_sha: str):
        self.env, self.conn, self.acc, self.repo, self.config = env, conn, acc, repo, config
        self.rules, self.default, self.rules_sha = rules, default, rules_sha
        self.tz = env.settings.timezone

    def write(self, op: core.WriteOp) -> core.Written:
        op = core.WriteOp(op.action, op.remote_key, op.etag, op.fields | {"author_email": AUTHOR_EMAIL})
        return notes.land_locked(self.env, self.conn, self.acc, op, None, author=AUTHOR)

    def keep(self, item: sqlite3.Row, path: str, state: str, region_sha: str, tags_written: str | None, tags_own: bool) -> None:
        with db.write(self.conn):
            self.conn.execute(
                "INSERT INTO meeting_file (item_id, vault_id, path, content_hash, region_sha, state, at, tags_written, tags_own, rules_sha)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (item_id) DO UPDATE SET vault_id = excluded.vault_id, path = excluded.path,"
                " content_hash = excluded.content_hash, region_sha = excluded.region_sha, state = excluded.state, at = excluded.at,"
                " tags_written = excluded.tags_written, tags_own = excluded.tags_own, rules_sha = excluded.rules_sha, layout = 2",
                (item["id"], self.acc.id, path, item["content_hash"], region_sha, state, store.now_iso(self.env.now()), tags_written,
                 int(tags_own), self.rules_sha))

    def attempt(self, item: sqlite3.Row, row: sqlite3.Row | None) -> int:
        """`file`, and once more when the file changed in the vault while loam wrote it (its version is stored by then)."""
        try:
            return self.file(item, row)
        except (notes._Refusal, NotFound):
            pass
        try:
            return self.file(item, self.conn.execute("SELECT * FROM meeting_file WHERE item_id = ?", (item["id"],)).fetchone())
        except (notes._Refusal, NotFound):
            _say(self.conn, self.acc.id, "warning", f"{row['path'] if row else 'A new meeting'}: changed in the vault while loam wrote it;"
                                                    " tried again next time")
            return 0

    def refuse(self, item: sqlite3.Row, row: sqlite3.Row | None, why: str) -> None:
        """A meeting whose file the vault refuses (`refused`; `at`, when it was last tried): said, and tried again when the
        meeting changes or a day later, so said at most once a day."""
        path = row["path"] if row else ""
        _say(self.conn, self.acc.id, "warning", f"{path or json.loads(item['data_json']).get('title') or 'A meeting'}: {why};"
                                                " tried again when the meeting changes, or tomorrow")
        self.keep(item, path, "refused", row["region_sha"] if row else "", row["tags_written"] if row else None, bool(row and row["tags_own"]))

    def file(self, item: sqlite3.Row, row: sqlite3.Row | None) -> int:
        """Bring one meeting's file up to date. The commits it made (0 or 1)."""
        if row is not None and (row["vault_id"] != self.acc.id or row["state"] == "refused"):
            row = None  # filed into another vault before (this one adopts or makes its own), or refused: tried afresh
        meeting = json.loads(item["data_json"])
        want = region(item, self.tz)
        tags = tags_line(tags_for(meeting, self.rules, self.default))
        found = _note(self.conn, self.acc, item["remote_key"], row)
        if found is None and row is None:  # a new meeting: its file
            text = new_file(item, self.tz, tags)
            path = filename(self.config.folder, _local(item, self.tz).date(), meeting.get("title") or "", self.repo.tree())
            if len(text.encode("utf-8")) > vault.NOTE_MAX:
                _say(self.conn, self.acc.id, "warning", f"{path}: the meeting is larger than a note loam writes ({vault.NOTE_MAX // (1024 * 1024)} MB); not filed")
                self.keep(item, path, "too_large", sha(want), None, False)
                return 0
            written = self.write(core.WriteOp("create", fields={"path": path, "body": text}))
            self.keep(item, written.remote_key, "written", sha(want), tags, False)
            return 1
        if found is None:  # gone from where it was, and nowhere else: removed, once the vault synced since it was written
            if (self.acc.source["last_synced_at"] or "") > row["at"]:
                _say(self.conn, self.acc.id, "ok", f"{row['path']}: removed from the vault; loam won't make it again")
                self.keep(item, row["path"], "removed", row["region_sha"], row["tags_written"], bool(row["tags_own"]))
            return 0
        path, data = found["remote_key"], json.loads(found["data_json"])
        if data.get("too_large"):
            if row is None or row["state"] != "too_large":
                _say(self.conn, self.acc.id, "warning", f"{path}: larger than loam reads whole ({vault.NOTE_MAX // (1024 * 1024)} MB); left as it is")
            self.keep(item, path, "too_large", row["region_sha"] if row else sha(want), None, True)
            return 0
        try:
            text = was = self.repo.blob(found["etag"]).decode("utf-8")
        except UnicodeDecodeError:  # loam writes only UTF-8: what it can't read whole it leaves
            text = was = None
        old = row is not None and row["layout"] == 1  # written before 2026-10-27, between the markers: converted now, once
        if text is not None and (old or row is None):
            text = unmarked(text, row["region_sha"] if old else None, want)
        converted = text != was
        now = None if text is None else current_region(text)
        if now is None:
            if row is None or row["state"] != "detached":
                gone = "isn't UTF-8" if text is None else f"has no {TRANSCRIPT} line"
                _say(self.conn, self.acc.id, "ok", f"{path}: {gone}; loam leaves it as it is and won't write it again")
            self.keep(item, path, "detached", row["region_sha"] if row else sha(want), None, True)
            return 0
        if row is None:  # found with no row (the vault connected again): adopted as it is, and only what reads as loam's is
            state = "written" if now == want else "edited"
            region_sha, content, tags_written = sha(want), item["content_hash"], tags
            tags_own = tags_in(text) != tags  # a line in loam's form with other tags is yours (you changed it)
        else:
            state, region_sha, content, tags_written, tags_own = row["state"], row["region_sha"], row["content_hash"], row["tags_written"], bool(row["tags_own"])
        if old:  # converted: changed by you, it stays as it is, loam's again only once it reads as loam writes it today
            state, region_sha = ("written" if now == want else "edited"), sha(want)
        new_region = None
        if content != item["content_hash"]:  # the meeting changed in Granola
            if sha(now) == region_sha:
                new_region, state, region_sha = want, "written", sha(want)
            else:
                state = "edited"
                _say(self.conn, self.acc.id, "ok", f"{path}: you changed what loam wrote; the meeting changed in Granola, and your version stays")
        if tags_own and tags_written is not None and has_line(text, tags_written):  # you put loam's line back: loam's again
            tags_own = False
        new_tags = tags if not tags_own and tags != tags_written else None
        merged, replaced = merge(text, new_region, tags_written, new_tags)
        if new_tags is not None and not replaced:  # the line isn't as loam wrote it: yours from now on
            tags_own, new_tags = True, None
        elif new_tags is not None:
            tags_written = new_tags
        made = 0
        if merged != was:
            written = self.write(core.WriteOp("update", path, found["etag"], {"body": merged}))
            path, made = written.remote_key, int(not written.existed)
            if made and converted:
                _say(self.conn, self.acc.id, "ok", f"{path}: converted to the layout without the {START} … {END} lines")
        self.keep(item, path, state, region_sha, tags_written, tags_own)
        return made


def work(env: engine.Env, vault_id: int, cancelled: threading.Event | None = None) -> None:
    """One job: file what waits, oldest first, at most RUN_FILES commits within RUN_BUDGET seconds. A file that
    changed in the vault while loam wrote it is tried once more, else next time; a push or the vault failing fails the
    vault, as a sync would, and the rest wait."""
    cancelled = cancelled or threading.Event()
    deadline = time.monotonic() + RUN_BUDGET
    with closing(env.connect()) as conn:
        if due(conn, env.now()) != [vault_id]:
            return
        granola, row, source = _target(conn)
        config = GranolaConfig.model_validate(json.loads(granola["config_json"]))
        default = json.loads(granola["default_tags_json"] or "[]")
        rules = rules_sha(config, default)
        acc = notes.Access(row, vault.VaultConfig.model_validate(json.loads(row["config_json"])), "write", True, source)
        try:
            repo = vault.Repo(engine.make_ctx(env, row, []))
            if not repo.cloned:
                return
            filing = _Filing(env, conn, acc, repo, config, parse_rules(config.tag_rules), default, rules)
            made = 0
            for item, kept in _pending(conn, granola["id"], vault_id, rules, env.now()):
                if made >= RUN_FILES or cancelled.is_set() or time.monotonic() > deadline:
                    return  # the rest next time
                try:
                    made += filing.attempt(item, kept)
                except (core.Refused, ApiError) as exc:  # this meeting's file only (a symlink on its way, no free name)
                    if isinstance(exc, ApiError) and exc.status != 422:
                        raise
                    filing.refuse(item, kept, exc.message if isinstance(exc, ApiError) else str(exc))
        except (ApiError, core.IntegrationError, SecretError) as exc:  # the vault failing: its backoff says when, as a sync's
            message, attention = (exc.message, False) if isinstance(exc, ApiError) else engine._classify(exc)
            if not isinstance(exc, ApiError):  # land_locked logged its own
                _say(conn, vault_id, "error", message)
            store.record_run(conn, vault_id, outcome="error", error=message, attention=attention, now=env.now(), timezone=env.settings.timezone)
