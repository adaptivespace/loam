"""Note lint: a knowledge note's shape as plain code, for the curator and any agent that writes notes. It
returns problems and never rewrites a note.

The rules are a Karpathy-style wiki's (a frontmatter header, a folder per type, typed links at the end):
- frontmatter, which parses, with a `title`, a `type`, `created` and `updated` dates, and `sources`, when it's there, a list;
  and a one-line `summary:` where the vault asks for one (`summary_paths`: what its generated index shows);
- the type is one the vault's linted notes use (as loam holds them: a new note's type doesn't vouch for itself), and the
  note is in the folder most notes of its type are in;
- a `### Related to` section linking at least two notes that exist, a `### Tags` section, and a `### Source` (or
  `### Sources`) section when `sources` lists any.

Nothing of one vault is in this code: the types and their folders are read from the vault's own notes, as the editor
picks a new note's folder (web/src/lib/noteedit.ts `kinds`), and which notes are linted is the vault's configuration,
`lint_paths` (Settings → Sources). A note is linted when it's in a folder inside a lint path; the files at a lint path's
top (an index, a glossary, a log) are its hubs, not typed notes.
"""

import re
from collections import Counter
from datetime import date
from pathlib import PurePosixPath

from loam.integrations import vault

HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t#]*$")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")  # under a line of text, it makes that line a heading


def _folder(prefix: str) -> str:
    return vault.nfc(prefix).rstrip("/") + "/"


def prefix(path: str, prefixes) -> str | None:
    """The lint path the note is linted under (it's in a folder inside it), or None."""
    path = vault.nfc(path)
    for p in prefixes:
        q = _folder(p)
        if path.casefold().startswith(q.casefold()) and "/" in path[len(q):]:
            return q
    return None


def named_index(path: str, index_paths) -> bool:
    """Whether the note is one of the vault's named index notes (`index_paths`): the very note, in any case and
    Unicode form, never a note inside a folder of that name. The vault lint's rule and the write lint's alike."""
    return vault.nfc(path).casefold() in {vault.nfc(p).casefold() for p in index_paths}


def typed(path: str, prefixes, index_paths=()) -> bool:
    """A typed note, the one the shape rules are for: in a folder inside a lint path, and not one of the vault's named
    index notes, a hub. The write lint's, the vault lint's and `list_notes`' `needs_summary` alike."""
    return prefix(path, prefixes) is not None and not named_index(path, index_paths)


def summary_problem(path: str, fm: dict, summary_paths) -> str | None:
    """The `summary` rule: what's wrong with the note's `summary:` where the vault asks for one (`summary_paths`),
    or None. Asked only of a note whose frontmatter reads and has a top-level `type`: one without is its `frontmatter` or
    `type` problem first, and a summary comes with mending it; never of agents' instructions (AGENTS.md), which no agent
    writes. The lint's rule and `list_notes`' `needs_summary` alike, so a backfill is offered only what it can mend."""
    kind = fm.get("type")
    if not vault.under(path, tuple(summary_paths)) or not (isinstance(kind, str) and kind.strip()) \
            or vault.nfc(PurePosixPath(path).name).casefold() in vault.INSTRUCTIONS:
        return None
    summary = fm.get("summary")
    if isinstance(summary, str) and summary.strip() and "\n" not in summary.strip():
        return None
    return "frontmatter: no summary (one line on what the note says)" if summary is None or (isinstance(summary, str) and not summary.strip()) \
        else "frontmatter: summary must be one line of text"


def needs_summary(path: str, fm: dict, config) -> bool:
    """Whether the vault lint asks this note (its frontmatter `fm`, as its item holds it) for a `summary:`: typed,
    not append-only (the vault lint reads none: they're only ever added to) and short of one by the `summary` rule.
    What `list_notes` with `needs_summary` lists, for the curator's backfill."""
    return typed(path, config.lint_paths, config.index_paths) and not vault.under(path, tuple(config.append_only_paths)) \
        and summary_problem(path, fm, config.summary_paths) is not None


def nearest_index(key: str, folders: dict[str, str]) -> str | None:
    """Of the named indexes (each one's path as compared, NFC and any case → the folder it covers, `/`-ended, "" at the
    root), the one in the deepest folder above the note whose path, as compared, is `key`; of two in one folder, the
    first by path. The vault lint's rule (`not_in_index`) and the generated index's (loam.vault_index) alike."""
    found = [(-len(folder), k) for k, folder in folders.items() if key.startswith(folder)]
    return min(found)[1] if found else None


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _date(value) -> bool:
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])", value):
        return False
    try:
        date.fromisoformat(value[:10])
    except ValueError:
        return False
    return True


def _sections(body: str) -> dict[str, str]:
    """Each `###` section's text, by its heading in lower case, up to the next heading of level 3 or higher. Fenced code
    isn't read."""
    out: dict[str, str] = {}
    key = None
    for line in vault._unfenced(body).split("\n"):
        m = HEADING.match(line.rstrip("\r"))
        if m and len(m[1]) <= 3:
            key = m[2].strip().casefold() if len(m[1]) == 3 else None
            if key is not None:
                out.setdefault(key, "")
        elif key is not None:
            out[key] += line + "\n"
    return out


def _census(notes: dict[str, dict], prefixes, under: str) -> tuple[dict[str, Counter], dict[str, str]]:
    """The types the notes linted under one lint path use, each with the folders its notes are in, and as spelled."""
    census: dict[str, Counter] = {}
    spelled: dict[str, str] = {}
    for p, e in notes.items():
        if isinstance(e.get("type"), str) and e["type"].strip() and (prefix(p, prefixes) or "") == under and "/" in p:
            census.setdefault(e["type"].strip().casefold(), Counter())[_parent(p)] += 1
            spelled.setdefault(e["type"].strip().casefold(), e["type"].strip())
    return census, spelled


def header(text: str, parsed: bool | None = None) -> str | None:
    """The `frontmatter` rule's problem with a note's text, or None: it has none, or one that doesn't read as YAML. The
    rule of `problems`, and of an edit (loam.notes), which mustn't break a frontmatter that read. `parsed`: what
    vault.frontmatter said of it, when the caller has it."""
    if text.removeprefix("\ufeff").split("\n", 1)[0].rstrip("\r") != "---":
        return "No frontmatter: start the note with a --- block holding its title, type, created and updated"
    return None if (vault.frontmatter(text)[2] if parsed is None else parsed) else "Its frontmatter doesn't read as YAML"


def problems(path: str, text: str, notes: dict[str, dict], prefixes=(), memo: dict | None = None, summary_paths=(),
             closing: bool = True) -> list[dict]:
    """What's wrong with the note at `path` whose whole text is `text`, as [{"rule", "message"}]: `notes` is the vault's
    index as the caller may see it (path → entry with its `type`), which the type, folder and link rules are checked
    against; `prefixes`, the vault's lint paths (empty: every note in a folder is a peer). `memo`: a dict the caller keeps
    while it checks many notes against the same `notes` (the vault lint), so what's read from all of them is read
    once, not once a note. `summary_paths`: where the vault asks for a `summary:` (none, nowhere). `closing` False: not
    asked for its closing sections (Related to, Tags, Source), as your note in a base kept in loam isn't
    (loam.notes.yours): it's yours to shape, and an agent only adds to it."""
    out: list[dict] = []
    memo = {} if memo is None else memo

    def flag(rule: str, message: str) -> None:
        out.append({"rule": rule, "message": message})

    fm, body, parsed = vault.frontmatter(text)
    if (problem := header(text, parsed)) is not None:
        flag("frontmatter", problem)
    title = fm.get("title")
    if not (isinstance(title, str) and title.strip()):
        flag("title", "frontmatter: no title")

    under = prefix(path, prefixes) or ""
    if ("census", under) not in memo:
        memo["census", under] = _census(notes, prefixes, under)
    census, spelled = memo["census", under]
    kind = fm.get("type")
    if not (isinstance(kind, str) and kind.strip()):
        flag("type", "frontmatter: no type")
    elif census and kind.strip().casefold() not in census:
        flag("type", f"type {kind.strip()!r} isn't one this vault uses: {', '.join(sorted(spelled.values()))}")
    elif census:
        home = sorted(census[kind.strip().casefold()].items(), key=lambda c: (-c[1], c[0]))[0][0]
        if vault.nfc(_parent(path)).casefold() != vault.nfc(home).casefold():
            flag("folder", f"a {kind.strip()} note goes in {home}/, where most of this vault's {kind.strip()} notes are")
    for field in ("created", "updated"):
        if not _date(fm.get(field)):
            flag("dates", f"frontmatter: {field} isn't a date (YYYY-MM-DD)")
    sources = fm.get("sources")
    if sources is not None and not isinstance(sources, list):
        flag("sources", "frontmatter: sources must be a list")
    if (problem := summary_problem(path, fm, summary_paths)) is not None:
        flag("summary", problem)

    if not closing:
        return out
    sections = _sections(body)
    related = sections.get("related to")
    if related is None:
        flag("related", "No ### Related to section")
    else:
        resolver = memo["resolver"] = memo.get("resolver") or vault.Resolver(notes)
        linked = {resolver.resolve(t) for t in vault.outgoing(related)[0]} - {None, path}
        if len(linked) < 2:
            flag("related", f"### Related to links {len(linked)} existing note{'' if len(linked) == 1 else 's'}; it needs at least 2")
    if "tags" not in sections:
        flag("tags", "No ### Tags section")
    if isinstance(sources, list) and sources and not {"source", "sources"} & sections.keys():
        flag("source", "sources is set, but there's no ### Source section")
    return out
