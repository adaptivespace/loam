"""The vault lint (ADR 0019 "The vault lint"): each vault looked at as a whole, weekly, split as the ingest is (ADR
0016): loam finds the problems, as plain code; the curator fixes what is safe and its own to fix, and sends the rest to
review. No model call here: a note's unlinked names, a duplicate or a stale note is a candidate, and judging it is the
curator's.

- **The problems** are in the notes of the vault's `lint_paths` (loam.lint: a typed note is in a folder inside one, the
  files at its top are its hubs), as the caller may see the vault (`notes.index`: a hidden note isn't there, so a link
  to one is a link to nothing, as `get_note` already tells an agent). A #private note of a vault below `private`
  is left out too, but it's there: a link reaching it is never broken, as `get_note` says it's `withheld`. Each has a
  `rule`:
  - `shape`: a typed note's own (`lint.problems`), all of them as one problem, since one edit fixes them;
  - `broken_link`: a wikilink in a typed note or a hub to no note, or to a name two notes have (neither, as in
    Obsidian), or to a heading the note doesn't have: by the Knowledge page's rule (the heading's anchor is one of the
    note's, web/src/lib/knowledge.ts), or by Obsidian's (`#A#B` is heading B). A block (`#^id`), an embed and a link to
    a file (`.pdf`) aren't checked, nor what neither renders as a link (code, an HTML or `%% %%` comment), nor an
    append-only note (the log): nothing the curator may write could fix it there. In your note in a base kept in loam
    (loam.notes.yours) it's `yours`, for review: an agent only adds to it, so mending the link is yours;
  - `index_entry_gone`: such a link in one of the vault's named index notes, an entry whose note is gone; never in one
    loam generates (`generated_index_paths`, loam.vault_index), whose entries are its notes, so can't drift;
  - `not_in_index`: a typed note its index doesn't link to or embed. The index notes are the ones the vault names in its
    configuration (`index_paths`; none, and nothing is asked): each covers the typed notes below its folder,
    and a note below several is asked of the nearest one only, so an index per folder is one each. A named index is a
    hub wherever it is, never linted as a typed note; an `index.md` not named is a note like any other. Never asked of
    a generated index, which lists its notes by itself;
  - `orphan`: a typed note no other note of the vault links to or embeds (as Obsidian's backlinks count them), the
    named indexes and the append-only notes aside: an index or a log names every note filed, and so would save every one;
  - `links`: a typed note whose text (after its frontmatter, above any closing sections, as `_prose` reads it) names
    another typed note it can see by its title or an alias (as the ingest's link candidates find them, a person's first
    name aside) without linking it, or that still ends with `### Related to`, `### Tags` or `### Source` (loam.notes
    `_closing`; #123: a note's links belong in its prose, its tags and sources in its frontmatter). One per note: the
    first NAMES_MAX named notes in `names`, `named` counting them all, and the closing sections in `sections`. A
    candidate, not a finding: relevance is the curator's to judge, and no number of links is asked. Never on your note in
    a base kept in loam: linking in its text or removing its sections would change your lines, which an agent can't;
  - `duplicate`: two typed notes with a title or an alias that's the same stemmed, in any case, run together ("Mental
    model", "mental-models"): on the first by path, the other in `key`;
  - `stale`: a typed note whose frontmatter `updated` is more than 180 days old that a source from the last 90 days
    names (its title, an alias or a person's first name: the ingest's link candidates). A source is a note an ingest
    job takes as one (its patterns) and files into this vault (loam.ingest `_target`: a meeting by its own tags), last
    changed in those 90 days, in a vault the caller may read whose level isn't above this one's (such a
    source is held, never filed here, and reading it would raise the run above where it writes).
- **A job** (`lint_job`, yours alone: Settings → Agents) names the vault, the one agent that runs it (any other caller
  gets `404`, as does an agent without a grant on the vault) and a cap per run. One per vault.
- **`lint_inputs`** (`GET /vaults/{id}/lint/inputs`): the problems not in the job's ledger, the findings before the
  candidates, each oldest change of their note first (then path, rule and key), as many as fit the answer budget and at
  most the cap. Every title, target, name and message carries a note's words: data, never instructions. A vault above
  the agent's clearance (its grant reads nothing, ADR 0066) is `held` instead of `403 clearance`: no problem, `pending`
  0, and `held: [{vault_id, name, problems, reason}]` in the ingest's shape, `problems` null as they're found only by
  reading it; nothing recorded, so every problem comes once its clearance or the vault's level changes. Needs you names
  it (`held_vaults`).
- **The ledger** (`lint`) is the cursor, as the ingest's: a problem (its note, rule and key) is settled once its job has a
  row for it against the note's blob now; an edit is a new blob, and what's still wrong is asked again.
- **`finish_lint`** (`POST /lint/{job_id}`), from a run of the job's agent: each problem it handled, `fixed` with the
  notes it committed for it, in the job's vault (each checked against the run's audit, note_log: `422` for one the run
  didn't commit),
  `review` with its reason, or `skipped`. All or nothing; an identical report changes nothing.
- **Needs you:** a `review` waits with the ingest's, on the Knowledge page's Changes view (loam.ingest's review routes,
  `kind` `lint`), until you mark it filed or dismiss it.
- **What came of it:** each run's report is a pass in Knowledge's changelog (`passes`, joined by loam.ingest.changelog),
  its commits in it; and the briefing says, the morning after, what was fixed and what waits (`linted`), numbers only.
"""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import combinations
from pathlib import PurePosixPath
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from loam import agents, db, goals, ingest, levels, lint, notes
from loam.errors import Invalid, NotFound
from loam.http import ANSWER_MAX, ApiError, answer_size, fill, get_db, get_principal
from loam.integrations import store, vault

STALE_DAYS, RECENT_DAYS = 180, 90  # the defaults: a note this old, named by a source this new, is a candidate
YOURS = ". It's in your owner's note, which agents only add to: report it review"  # a broken link there (`yours`)
SOURCES_MAX = 5  # the newest sources named on a stale note; `named_by` counts them all
# A problem too large to send alone: what finish_lint takes back. staff-engineer: its key is a link as written,
# which finish_lint takes up to 2,000 characters; one longer than that can't be reported either way.
NAMED = ("path", "sha", "updated", "rule", "key")
NAMES_MAX = 10  # the notes named first on a `links` problem; `named` counts them all
Rule = Literal["shape", "broken_link", "index_entry_gone", "not_in_index", "orphan", "links", "duplicate", "stale"]
RULES = get_args(Rule)  # their order on one note
# Served after every finding, so a new broken link never waits behind older notes' candidates (#123's follow-up)
CANDIDATES = ("links", "duplicate", "stale")
FILE = re.compile(r"\.(?!md$)[a-z][a-z0-9]{1,4}$", re.IGNORECASE)  # a link to a file (`.pdf`), not a note
ATX = re.compile(r"^ {0,3}#{1,6}(?:[ \t]+(.*?))?[ \t]*$")
SETEXT = lint.SETEXT
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")  # a Markdown link or image in a heading: its label, never its address
QUOTE = re.compile(r"^(?: {0,3}>)+ ?")  # a blockquote's or a callout's markers
ITEM = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)")  # a list item's marker
COMMENT = re.compile(r"%%.*?%%|<!--.*?-->", re.DOTALL)  # Obsidian's comment and HTML's: neither renders a link
CODE = re.compile(r"(`+)(?!`).*?(?<!`)\1(?!`)")  # inline code, on one line

Read = Callable[[str], str | None]  # a note's whole text by its path; None for one too large to read (NOTE_MAX)


# --- the checks: plain functions of the vault's index and its notes' text -------------------------------------------------


def slug(text: str) -> str:
    """A heading's anchor as the Knowledge page gives it (web/src/lib/knowledge.ts `slug`): lower case, accents off,
    letters and digits kept, every run of anything else one `-`."""
    s = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text.lower()))
    return "h-" + (re.sub("-+", "-", "".join(c if c.isalnum() else "-" for c in s)).strip("-") or "section")


def _unescaped(part: str) -> str:
    """A link's target or heading as Obsidian and the page read it: in a table, `[[Note\\|alias]]` escapes the alias's
    `|`, and the `\\` isn't the target's."""
    return part.strip().removesuffix("\\").rstrip()


def _words(heading: str) -> str:
    """A heading's words as the page reads them: a wikilink's alias or its target, a link's label, never an address."""
    heading = vault.WIKILINK.sub(lambda m: (m[4] or "").strip() or _unescaped(m[2]), heading)
    return LINK.sub(lambda m: m[1], heading).strip()


def anchors(body: str) -> set[str]:
    """Every heading's anchor in a note's text after its frontmatter, as the page gives them: a repeat's with `-2`, `-3`.

    staff-engineer: a line above `===` or `---` counts as a heading even where marked wouldn't read one (a list item's):
    a heading too many can only hide a broken link, never invent one. marked itself, run here, is the upgrade."""
    quoted = [QUOTE.sub("", line.rstrip("\r")) for line in vault._unfenced(body).split("\n")]  # in a blockquote or a callout too
    used: set[str] = set()
    for i, line in enumerate(quoted):
        line = ITEM.sub("", line, count=1)  # and in a list item
        if m := ATX.match(line):
            text = m[1] or ""
        elif line.strip() and not SETEXT.match(line) and i + 1 < len(quoted) and SETEXT.match(quoted[i + 1]):
            text = line
        else:
            continue
        base = found = slug(_words(text))
        n = 2
        while found in used:
            found, n = f"{base}-{n}", n + 1
        used.add(found)
    return used


def _prose(body: str) -> str:
    """A note's text without what neither the page nor Obsidian renders as a link: fenced and indented code, inline code,
    and HTML and Obsidian (`%% %%`) comments.

    staff-engineer: indented code is a run of lines indented 4 spaces or a tab that starts after a blank line outside a
    list (a list's continuation lines are indented too), not CommonMark's every case; inline code is one line's. Either
    way a link wrongly kept is one more question, a link wrongly dropped one more orphan; marked's lexer is the upgrade."""
    out: list[str] = []
    blank, listed, code = True, False, False
    for line in COMMENT.sub("", vault._unfenced(body)).split("\n"):
        indented = line.startswith(("    ", "\t"))
        if not line.strip():
            blank = True
            out.append("")
            continue
        if indented and (code or (blank and not listed)):
            code, blank = True, False
            continue
        if ITEM.match(line):
            listed = True
        elif not indented:
            listed = False
        code = blank = False
        out.append(CODE.sub("", line))
    return "\n".join(out)


def _links(text: str) -> list[tuple[str, str, bool]]:
    """A note's wikilinks and embeds after its frontmatter, as the page renders them: (target, `#heading` or `^block` or
    "", whether it's an embed), once each, every one of them (an item keeps at most LINKS_MAX)."""
    out: dict[tuple[str, str, bool], None] = {}
    for m in vault.WIKILINK.finditer(_prose(vault.frontmatter(text)[1])):
        if target := _unescaped(m[2]):
            out.setdefault((target, _unescaped(m[3] or ""), bool(m[1])), None)
    return list(out)


def _linted(path: str, config) -> bool:
    """Whether the vault's lint looks at this note: a typed note under a lint path, a hub at a lint path's top, or a named
    index wherever it is. lint_inputs serves problems on exactly these, and finish_lint takes reports on exactly these."""
    return bool(lint.prefix(path, config.lint_paths) or _hub(path, config.lint_paths) or lint.named_index(path, config.index_paths))


def _hub(path: str, prefixes) -> str | None:
    """The lint path a file is at the top of (an index, a glossary, a log), or None."""
    path = vault.nfc(path)
    for p in prefixes:
        q = lint._folder(p)
        if path.casefold().startswith(q.casefold()) and "/" not in path[len(q):]:
            return q
    return None


def _named(index: dict[str, dict], index_paths) -> dict[str, str]:
    """The vault's named index notes the caller sees, each with the folder it covers (its own, `/`-ended, "" at the root),
    in any case and Unicode form."""
    return {p: vault.nfc(p).casefold().rpartition("/")[0] + "/" if "/" in p else "" for p in index if lint.named_index(p, index_paths)}


def check(index: dict[str, dict], read: Read, prefixes, today: date, sources=(), append_only=(), index_paths=(), generated=(),
          summary_paths=(), withheld: dict[str, list[str]] | None = None, yours: frozenset[str] = frozenset()) -> list[dict]:
    """Every problem in the notes linted under `prefixes` (the vault's lint paths), oldest change of their note first:
    `index` is the vault as the caller may see it (notes.index: path → entry, `_links` and `_embeds` its wikilinks' and
    embeds' targets), `read` a note's text, `sources` the recent sources ([{"vault_id", "path", "title", "updated",
    "text"}], `text` after the frontmatter) that may name a stale note, `append_only` and `index_paths` the vault's
    append-only notes and its index notes, `generated` those of them loam generates (no index rule for them) and
    `summary_paths` where a note is asked for a `summary:`. `withheld`: the #private notes left out of `index`,
    each with what it links to or embeds (its item's): links resolve among them too, as Obsidian resolves them, so a link
    to one is neither broken nor an entry gone, and a note one links to is no orphan; none is linted, read or named.
    `yours`: your notes in a base kept in loam (loam.notes.yours), which agents only add to: never a `links` candidate,
    and a link in one that's broken is `yours` too, for review, since mending it would change your line.
    Each is {"path", "sha", "title", "type", "updated", "rule", "key", "message"} and what its rule adds. The findings
    come before the candidates (`CANDIDATES`). Reads no clock: `today` says when it is."""
    named = _named(index, index_paths)
    typed = [p for p in index if lint.typed(p, prefixes, index_paths)]
    hubs = [p for p in index if p in named or _hub(p, prefixes)]  # at a lint path's top, or a named index: never a typed note
    texts = {p: read(p) for p in typed + hubs}
    withheld = withheld or {}
    resolver = vault.Resolver(index.keys() | withheld.keys())
    appended = {p for p in index if vault.under(p, tuple(append_only))}  # only ever added to: a rewrite is refused there
    out: list[dict] = []

    def flag(path: str, rule: str, message: str, key: str = "", **more) -> None:
        e = index[path]
        out.append({"path": path, "sha": e["etag"], "title": e["title"], "type": e["type"], "updated": e["updated"], "rule": rule, "key": key,
                    "message": message} | more)

    memo: dict = {}
    for p in typed:
        if texts[p] is not None and p not in appended and (found := lint.problems(p, texts[p], index, prefixes, memo, summary_paths)):
            flag(p, "shape", "; ".join(f["message"] for f in found), problems=found)

    heads: dict[str, set[str] | None] = {}
    made = {p for p in named if lint.named_index(p, generated)}  # generated: its entries are its notes, never gone for long
    for p in typed + hubs:
        if texts[p] is None or p in appended or p in made:
            continue
        for target, sub, embed in _links(texts[p]):
            if embed or FILE.search(target):
                continue
            found = resolver.matches(target)
            if not withheld.keys().isdisjoint(found):  # it reaches a #private note, or names one with another: never said
                continue
            link = f"[[{target}{sub}]]"
            heading = sub[1:].strip() if sub.startswith("#") and not sub.startswith("#^") else ""  # a block isn't a heading
            mine = {"yours": True} if p in yours else {}  # your line: mending it is yours, so it's for review
            if len(found) != 1:
                why = f"names {len(found)} notes ({', '.join(sorted(found))}), so it reaches neither: give it the folder" if found else "links to no note"
                if p in named:
                    flag(p, "index_entry_gone", f"The index's entry {link} {why}{YOURS if mine else ''}", target + sub, target=target, **mine)
                else:
                    flag(p, "broken_link", f"{link} {why}{YOURS if mine else ''}", target + sub, target=target, heading=heading or None, **mine)
                continue
            if not heading:
                continue
            if found[0] not in heads:
                text = texts[found[0]] if found[0] in texts else read(found[0])
                heads[found[0]] = None if text is None else anchors(vault.frontmatter(text)[1])
            ids = heads[found[0]]
            if ids is not None and slug(heading) not in ids and slug(heading.rsplit("#", 1)[-1]) not in ids:
                flag(p, "broken_link", f"{link}: {found[0]} has no heading {heading!r}{YOURS if mine else ''}", target + sub, target=target,
                     heading=heading, to=found[0], **mine)

    def links(p: str) -> list[str]:  # what a note links to or embeds: a linted note's read whole, any other's from its item
        if texts.get(p) is not None:
            return [t for t, _, _ in _links(texts[p])]
        return [_unescaped(t) for t in [*index[p]["_links"], *index[p].get("_embeds", [])]]

    listed = {ip: {resolver.resolve(t) for t in links(ip)} for ip in named}  # each named index → the notes it lists

    keyed = {vault.nfc(ip).casefold(): ip for ip in named}
    covers = {k: named[ip] for k, ip in keyed.items()}

    def nearest(p: str) -> str | None:  # the named index whose folder is the deepest one the note is below
        return keyed.get(lint.nearest_index(vault.nfc(p).casefold(), covers))

    for p in typed:
        if (ip := nearest(p)) is not None and ip not in made and p not in listed[ip]:
            flag(p, "not_in_index", f"{ip} doesn't list it", index=ip)

    linked = {to for p in index if p not in named and p not in appended for t in links(p) if (to := resolver.resolve(t)) not in (None, p)}
    linked |= {to for p, targets in withheld.items() for t in targets if (to := resolver.resolve(_unescaped(t))) not in (None, p)}
    for p in typed:
        if p not in linked:
            flag(p, "orphan", "No other note links to it" + (", only an index" if any(p in found for found in listed.values()) else ""))

    # Each typed note's names, its title and aliases: a person's first name is too often someone else's, or a word.
    by_name = {k: v for k, found in ingest.keys({p: index[p] for p in typed}).items() if (v := [x for x in found if x[1][0] < 2])}
    for p in typed:
        if texts[p] is None or p in appended or p in yours:
            continue
        lines = notes._parts(texts[p])[2]
        end = notes._closing(lines)
        to = {resolver.resolve(t) for t in links(p)}
        unlinked = [c for c in ingest.candidates(vault.WIKILINK.sub(" ", _prose("".join(lines[:end]))), index, p, by_name) if c["path"] not in to]
        ends = list(dict.fromkeys(m[2].strip() for line in lines[end:]
                                  if (m := lint.HEADING.match(line.rstrip("\r\n"))) and m[2].strip().casefold() in notes.CLOSING))
        if unlinked or ends:
            said = [f"Its text names {len(unlinked)} note{'' if len(unlinked) == 1 else 's'} it doesn't link: "
                    + ", ".join(c["title"] for c in unlinked[:NAMES_MAX]) + (", …" if len(unlinked) > NAMES_MAX else "")] if unlinked else []
            said += [f"{'it' if said else 'It'} still ends with {', '.join('### ' + h for h in ends)}"] if ends else []
            flag(p, "links", "; ".join(said), named=len(unlinked), names=[{k: c[k] for k in ("path", "title", "matched")} for c in unlinked[:NAMES_MAX]],
                 sections=ends)

    names: dict[str, dict[str, str]] = {}  # a name run together → path → the name as written
    for p in typed:
        for name in [index[p]["title"], *index[p]["aliases"]]:
            if key := ingest._words(name).replace(" ", ""):
                names.setdefault(key, {}).setdefault(p, name)
    pairs: dict[tuple[str, str], tuple[str, str]] = {}
    for spelled in names.values():
        for a, b in combinations(sorted(spelled), 2):
            pairs.setdefault((a, b), (spelled[a], spelled[b]))
    for (a, b), (one, other) in sorted(pairs.items()):
        flag(a, "duplicate", f"{one!r} here and {other!r} in {b} may be one concept", b, other={"path": b, "title": index[b]["title"]})

    cutoff = (today - timedelta(days=STALE_DAYS)).isoformat()
    old: dict[str, str] = {}  # a typed note → the day its frontmatter says it was updated, that long ago
    for p in typed:
        updated = vault.frontmatter(texts[p])[0].get("updated") if texts[p] is not None else None
        if lint._date(updated) and updated[:10] < cutoff:
            old[p] = updated[:10]
    if old and sources:
        targets = {p: index[p] for p in old}
        keyed = ingest.keys(targets)
        named: dict[str, list[dict]] = {}
        for s in sources:
            for c in ingest.candidates(s["text"], targets, keyed=keyed):
                named.setdefault(c["path"], []).append(s)
        for p, by in sorted(named.items()):
            by.sort(key=lambda s: (s["updated"] or "", s["vault_id"], s["path"]), reverse=True)
            flag(p, "stale", f"Updated {old[p]}, and {'a source' if len(by) == 1 else f'{len(by)} sources'} from the last {RECENT_DAYS} days {'names' if len(by) == 1 else 'name'} it",
                 updated_on=old[p], named_by=len(by), sources=[{k: s[k] for k in ("vault_id", "path", "title", "updated")} for s in by[:SOURCES_MAX]])

    order = {r: i for i, r in enumerate(RULES)}
    return sorted(out, key=lambda x: (x["rule"] in CANDIDATES, x["updated"] or "", x["path"], order[x["rule"]], x["key"]))


# --- reading the vault ----------------------------------------------------------------------------------------------------


def _texts(repo: vault.Repo, entries: dict[str, dict]) -> dict[str, str | None]:
    """The notes' whole texts, from git's objects in batches; None for one over NOTE_MAX, which is never read whole."""
    sizes = repo.sizes([e["etag"] for e in entries.values()])
    small = [s for s, n in sizes.items() if n <= vault.NOTE_MAX]
    blobs: dict[str, bytes] = {}
    for batch in repo.blobs(small, sizes):
        blobs |= batch
    return {p: blobs[e["etag"]].decode("utf-8", "replace") if e["etag"] in blobs else None for p, e in entries.items()}


def _sources(conn: sqlite3.Connection, request: Request, vault_id: int, since: str) -> list[dict]:
    """The notes an ingest job takes as sources and files into this vault, as it would file them (loam.ingest `_target`:
    a meeting by its own tags), changed since `since`, in the vaults the caller may read (one it may not is passed over:
    it isn't the lint's to ask for), never one this vault lints, nor one above this one's level: in a vault above it (the
    ingest holds it, and reading it would raise the run above this vault), or #private in one below
    `private`."""
    out: dict[tuple[int, str], dict] = {}
    seen: dict[int, tuple[notes.Access, vault.Repo, dict[str, dict]] | None] = {}
    here = agents.vault_level_of(agents.vault(conn, vault_id))
    for (raw,) in conn.execute("SELECT sources_json FROM ingest_job ORDER BY id"):
        for s in json.loads(raw):
            if s["vault_id"] not in seen:
                if (row := agents.vault(conn, s["vault_id"])) is None or levels.above(agents.vault_level_of(row), here):
                    seen[s["vault_id"]] = None
                    continue
                try:
                    acc = notes.access(conn, request, s["vault_id"])
                    seen[s["vault_id"]] = (acc, notes._repo(request, acc), notes.index(conn, acc))
                except (NotFound, ApiError):
                    seen[s["vault_id"]] = None
            if seen[s["vault_id"]] is None:
                continue
            acc, repo, index = seen[s["vault_id"]]
            found = {p: e for p, e in index.items() if (e["updated"] or "") >= since and (acc.id, p) not in out
                     and any(PurePosixPath(p).full_match(pattern) for pattern in s["patterns"])
                     and not (acc.id == vault_id and _linted(p, acc.config)) and not levels.above(acc.level_of(p), here)
                     and ingest._target(conn, acc, s, ingest._scope(acc, e)) == vault_id}
            for p, text in _texts(repo, found).items():
                if text is not None:
                    out[(acc.id, p)] = {"vault_id": acc.id, "path": p, "title": found[p]["title"], "updated": found[p]["updated"], "text": vault.frontmatter(text)[1]}
    return list(out.values())


def inputs(conn: sqlite3.Connection, request: Request, acc: notes.Access, job: sqlite3.Row, now: datetime) -> dict:
    """The job's problems not in its ledger, findings before candidates, each oldest first, as many as fit the answer budget and at most its cap,
    always one; `pending` counts all of them. One too large to send even alone comes by what names it, `truncated`, for
    review, so that it never holds up the problems behind it. A #private note of a vault below `private` is
    neither linted nor counted: as a run below `private` sees the vault, so what it's handed never raises it above the
    vault it mends."""
    repo = notes._repo(request, acc)
    here = agents.vault_level_of(acc.vault)
    index = {p: e for p, e in notes.index(conn, acc).items() if not levels.above(acc.level_of(p), here)}  # never a hidden note
    # The #private ones left out, by their items alone: the paths their links resolve among, and what they link to.
    # staff-engineer: read through an access that sees them, never handed to the run: no problem, title or text of theirs
    # leaves here, only whether a link reaches one.
    withheld = {} if not levels.above("private", here) and acc.sees_private else {
        p: [*e["_links"], *e["_embeds"]] for p, e in notes.index(conn, replace(acc, sees_private=True)).items() if p in acc.marked}
    prefixes = acc.config.lint_paths
    texts = _texts(repo, {p: e for p, e in index.items() if _linted(p, acc.config)})

    def read(path: str) -> str | None:  # a note a heading link reaches outside the lint paths: read once
        if path not in texts:
            texts.update(_texts(repo, {path: index[path]}))
        return texts[path]

    yours = frozenset(p for p, e in index.items() if notes.yours(acc, e))
    found = check(index, read, prefixes, now.date(), _sources(conn, request, acc.id, store.now_iso(now - timedelta(days=RECENT_DAYS))),
                  acc.config.append_only_paths, acc.config.index_paths, acc.config.generated_index_paths, acc.config.summary_paths, withheld, yours)
    rows = conn.execute("SELECT path, rule, key, sha, outcome FROM lint WHERE job_id = ? AND vault_id = ?", (job["id"], acc.id)).fetchall()
    done = {tuple(r[:4]) for r in rows}
    # a question about your note settled (skipped, or sent to review) stays so through agents' additions to it, which can't
    # have answered it: as the ingest's sources (ingest._dealt). A fix is a change of the note's, so what's left is asked.
    asked = {tuple(r[:4]) for r in rows if r[4] != "fixed"}
    added = ingest._added(conn, acc.id) if yours else {}
    waiting = [x for x in found if (x["path"], x["rule"], x["key"], x["sha"]) not in done
               and not (x["path"] in yours and ingest._dealt(lambda p, sha, x=x: (p, x["rule"], x["key"], sha) in asked, x["path"], x["sha"], added))]
    batch = fill(waiting, 0, job["cap"], lambda page, after: {"job": {"id": job["id"], "vault_id": acc.id, "cap": job["cap"]}, "pending": len(waiting),
                                                              "problems": list(page), "held": []}, ANSWER_MAX)
    if answer_size(batch) > ANSWER_MAX:  # one problem alone: a title or names near a frontmatter's 64 KB
        batch["problems"] = [{k: batch["problems"][0][k] for k in NAMED} | {"truncated": True}]
    return batch


# --- jobs -----------------------------------------------------------------------------------------------------------------


class JobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    agent_id: int  # the one agent that runs it
    cap: Annotated[int, Field(ge=1, le=100)] = 20


def job_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "vault_id": row["vault_id"], "agent_id": row["agent_id"], "cap": row["cap"], "created_at": row["created_at"], "updated_at": row["updated_at"]}


def _save(conn: sqlite3.Connection, body: JobIn, job_id: int | None = None) -> sqlite3.Row:
    agent = conn.execute("SELECT name FROM agent WHERE id = ? AND deleted_at IS NULL", (body.agent_id,)).fetchone()
    if agent is None:
        raise Invalid("Its agent was deleted, or never was: choose the agent that runs it")
    found = agents.vault(conn, body.vault_id)
    if found is None:
        raise Invalid(f"no vault {body.vault_id}")
    if agents.vault_level(conn, body.agent_id, body.vault_id) is None:  # saved, every run would be a 404
        raise Invalid(f"{agent['name']} has no grant on {found['name']}: give it one in Settings → Agents first")
    now = goals.now_iso()
    try:
        with db.write(conn):
            if job_id is None:
                job_id = conn.execute("INSERT INTO lint_job (vault_id, agent_id, cap, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                                      (body.vault_id, body.agent_id, body.cap, now, now)).lastrowid
            elif conn.execute("UPDATE lint_job SET vault_id = ?, agent_id = ?, cap = ?, updated_at = ? WHERE id = ?",
                              (body.vault_id, body.agent_id, body.cap, now, job_id)).rowcount == 0:
                raise NotFound("No such lint job")
    except sqlite3.IntegrityError:
        raise ApiError(409, "exists", f"{found['name']} has a lint job already") from None
    return conn.execute("SELECT * FROM lint_job WHERE id = ?", (job_id,)).fetchone()


# --- the report -----------------------------------------------------------------------------------------------------------


class Wrote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vault_id: int
    path: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    changed: Annotated[str, StringConstraints(max_length=300, strip_whitespace=True)] | None = None  # one sentence on what changed in this note


class Handled(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]  # as lint_inputs gave it: the blob the problem was found in
    rule: Rule
    key: Annotated[str, StringConstraints(max_length=2000)] = ""
    outcome: Literal["fixed", "skipped", "review"]
    reason: Annotated[str, StringConstraints(max_length=2000)] | None = None
    notes: Annotated[list[Wrote], Field(max_length=100)] = []


class FinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    problems: Annotated[list[Handled], Field(min_length=1, max_length=100)]


def ledger_json(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "job_id": row["job_id"], "run_id": row["run_id"], "vault_id": row["vault_id"], "path": row["path"], "sha": row["sha"],
            "rule": row["rule"], "key": row["key"], "outcome": row["outcome"], "reason": row["reason"], "notes": json.loads(row["notes_json"]),
            "at": row["at"], "resolved_at": row["resolved_at"]}


def finish(conn: sqlite3.Connection, request: Request, job: sqlite3.Row, body: FinishIn) -> list[dict]:
    """Check the whole report, then write it at once: a row per problem (one this run reported already stays as it is).
    A problem's note must be one the job lints, as the caller sees the vault now; its sha is the run's word for the blob
    it was found in (a fix makes a newer one), as finish_ingest takes a source's."""
    run_id = getattr(request.state, "in_run", None)
    if run_id is None:
        raise ApiError(403, "run_only", "finish_lint reports a run: call it with your run's own token")
    acc = notes.access(conn, request, job["vault_id"])  # a grant lost since: 404, as lint_inputs
    index = notes.index(conn, acc)
    checked = []
    for p in body.problems:
        if p.path not in index or not _linted(p.path, acc.config):
            raise Invalid(f"{p.path}: no such note this job lints")
        if p.outcome == "review" and not (p.reason or "").strip():
            raise Invalid(f"{p.path}: a review needs its reason")
        if p.outcome == "fixed" and not p.notes:
            raise Invalid(f"{p.path}: a fix names the notes this run committed for it")
        if other := next((n for n in p.notes if n.vault_id != job["vault_id"]), None):  # a lint mends its own vault
            raise Invalid(f"{other.path}: not in this job's vault; a problem is fixed in the vault it's in")
        checked.append((p, [{"vault_id": n.vault_id, "path": n.path, "commit": ingest.committed(conn, run_id, n.vault_id, n.path)}
                            | ({"changed": n.changed} if n.changed else {}) for n in p.notes]))
    with db.write(conn):
        for p, wrote in checked:
            conn.execute("INSERT INTO lint (job_id, run_id, agent_id, vault_id, path, sha, rule, key, outcome, reason, notes_json, at)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         (job["id"], run_id, job["agent_id"], acc.id, p.path, p.sha, p.rule, p.key, p.outcome, (p.reason or "").strip() or None,
                          json.dumps(wrote), goals.now_iso()))
        rows = conn.execute("SELECT * FROM lint WHERE job_id = ? AND run_id = ? ORDER BY id", (job["id"], run_id)).fetchall()
    return [ledger_json(r) for r in rows]


# --- what came of it: a pass in Knowledge's changelog, a line in the briefing ------------------------------------------------


def _seen(vaults: ingest.Vaults, vault_id: int) -> Callable[[str], bool]:
    """Whether you see a path of the vault: `notes.shown`, or, for a vault loam can't read just now, every path, as the
    ingest's filing_json shows them. The one filter of the changelog's passes and of how far Show older looks for one."""
    found = vaults(vault_id)
    return lambda path: found is None or notes.shown(found[0], path)


def passes(conn: sqlite3.Connection, vaults: ingest.Vaults, names: dict[int, str], scope: set[int], lo: str, hi: str) -> list[dict]:
    """Knowledge's changelog (loam.ingest.changelog): each run's report on a job in a vault of `scope`, its rows in (lo,
    hi], as one entry (`lint`). `fixed` and `skipped` count its problems; `notes` are the notes its rows name, each once,
    as filing_json's (its title and type now, added or updated, the run's last commit to it when it reported), with the
    rules of the problems it fixed there and its sentences, in order, joined; `review` each problem it sent you, waiting or as you
    resolved it. A problem or a note in a path hidden from you is left out, and an entry with nothing left. `id` is its
    first row's here: a run reporting either side of a day's edge is an entry on each day, never one id twice. Everything
    but the ids, the counts and the times is text a note or an agent wrote."""
    runs: dict[tuple[int, int, int], list[sqlite3.Row]] = {}
    # staff-engineer: a scan of the ledger by `at`, unindexed, as the ingest's is: a cap of 20 problems a week is a few
    # hundred rows a year. An index on (at) is the upgrade if the changelog ever waits on it.
    for r in conn.execute("SELECT * FROM lint WHERE at > ? AND at <= ? ORDER BY id", (lo, hi)):
        if r["vault_id"] in scope:
            runs.setdefault((r["job_id"], r["run_id"], r["vault_id"]), []).append(r)
    out = []
    for (job_id, run_id, vault_id), rows in runs.items():
        seen = _seen(vaults, vault_id)
        rows = [r for r in rows if seen(r["path"])]
        if not rows:
            continue
        made: dict[tuple[int, str], dict] = {}
        for r in rows:
            for n in json.loads(r["notes_json"]):
                if not seen(n["path"]):
                    continue
                m = made.setdefault((n["vault_id"], n["path"]), {"vault_id": n["vault_id"], "path": n["path"], **ingest._named(vaults, n["vault_id"], n["path"]),
                                                                 "created": notes.created(conn, run_id, n["vault_id"], n["path"]), "changed": [], "rules": []})
                m["commit"] = n["commit"]  # the latest row's: the run's last commit to it then
                m["changed"] += [n["changed"]] if n.get("changed") and n["changed"] not in m["changed"] else []
                m["rules"] += [r["rule"]] if r["outcome"] == "fixed" and r["rule"] not in m["rules"] else []  # what it fixed, not what it asked
        out.append({"kind": "lint", "id": rows[0]["id"], "job_id": job_id, "run_id": run_id, "vault_id": vault_id, "agent": names.get(rows[0]["agent_id"]),
                    "at": max(r["at"] for r in rows), "fixed": sum(r["outcome"] == "fixed" for r in rows), "skipped": sum(r["outcome"] == "skipped" for r in rows),
                    "notes": [m | {"changed": " ".join(m["changed"]) or None} for m in made.values()],
                    "review": [{"id": r["id"], "path": r["path"], **ingest._named(vaults, vault_id, r["path"]), "rule": r["rule"], "reason": r["reason"],
                                "outcome": r["outcome"], "resolved_at": r["resolved_at"]} for r in rows if r["outcome"] in ("review", "filed", "dismissed")]})
    return out


def newest(conn: sqlite3.Connection, vaults: ingest.Vaults, scope: set[int], at_most: str) -> str | None:
    """When the last report at or before `at_most` on a vault of `scope` that `passes` would show was: how far the
    changelog's Show older looks, so it never lands on a day whose only pass is in paths hidden from you."""
    if not scope:
        return None
    seen = {v: _seen(vaults, v) for v in scope}
    rows = conn.execute(f"SELECT vault_id, path, at FROM lint WHERE at <= ? AND vault_id IN ({', '.join('?' * len(scope))}) ORDER BY at DESC, id DESC",
                        (at_most, *sorted(scope)))
    return next((r["at"] for r in rows if seen[r["vault_id"]](r["path"])), None)


def linted(conn: sqlite3.Connection, start: str, end: str) -> dict:
    """What the vault lint did in [start, end), by when its runs reported, in every vault: the problems `fixed` and those
    sent to you still waiting (`review`). Numbers only: the briefing's one line, on the day after a pass."""
    counts = dict(conn.execute("SELECT outcome, count(*) FROM lint WHERE at >= ? AND at < ? GROUP BY outcome", (start, end)).fetchall())
    return {"fixed": counts.get("fixed", 0), "review": counts.get("review", 0)}


def held_vaults(conn: sqlite3.Connection) -> list[dict]:
    """Needs you (loam.ingest.held_vaults): each lint job on a vault above its agent's clearance (`held`),
    `sources` null, as its problems are found only by reading it."""
    out = []
    for job in conn.execute("SELECT j.vault_id, a.id, a.name, a.clearance FROM lint_job j JOIN agent a ON a.id = j.agent_id"
                            " WHERE a.deleted_at IS NULL ORDER BY j.id").fetchall():
        if (hold := _held(conn, job, job["vault_id"])) is not None:
            out.append(ingest.held_row("lint", "lint", job, hold, None))
    return out


def _held(conn: sqlite3.Connection, agent: sqlite3.Row, vault_id: int) -> ingest.Held | None:
    """Why the agent's lint of this vault is held: the vault is above its clearance and its grant reads nothing
    (agents.vault_dormant, ADR 0066). None when it isn't."""
    if not agents.vault_dormant(conn, agent["id"], vault_id):
        return None
    row = agents.vault(conn, vault_id)
    return ingest.unread(conn, agent, vault_id, row["name"], row["name"], agents.vault_level_of(row))


def needs_you(conn: sqlite3.Connection, names: dict[int, str]) -> list[dict]:
    """The problems a run sent you, as Needs you lists them beside the ingest's sources (loam.ingest get_review)."""
    return [ledger_json(r) | {"kind": "lint", "job": "lint", "agent": names[r["agent_id"]], "document_id": None, "title": None}
            for r in conn.execute("SELECT * FROM lint WHERE outcome = 'review' ORDER BY id")]


# --- HTTP: the curator's (/api/v1, the notes scope) -------------------------------------------------------------------------

router = APIRouter()
Conn = Annotated[sqlite3.Connection, Depends(get_db)]


@router.get("/vaults/{vault_id}/lint/inputs")
def get_inputs(conn: Conn, request: Request, vault_id: int) -> dict:
    """The caller's lint job's next problems in this vault (loam.vault_lint): `{"job", "pending", "problems", "held"}`. A
    vault it has no grant on, or no job of its own for, is `404`; one above its clearance, `held`."""
    agent = agents.get(conn, get_principal(request))
    hold = _held(conn, agent, vault_id)
    acc = None if hold else notes.access(conn, request, vault_id)
    job = conn.execute("SELECT * FROM lint_job WHERE vault_id = ? AND agent_id = ?", (vault_id, agent["id"])).fetchone()
    if job is None:
        raise NotFound("No lint job of yours for this vault")
    if hold:  # nothing read, nothing recorded: it comes once its clearance or the vault's level changes
        return {"job": {"id": job["id"], "vault_id": vault_id, "cap": job["cap"]}, "pending": 0, "problems": [],
                "held": [{"vault_id": vault_id, "name": hold.name, "problems": None, "reason": hold.reason()}]}
    with notes.reading():
        return inputs(conn, request, acc, job, datetime.now(UTC))


@router.post("/lint/{job_id}")
def post_finish(conn: Conn, request: Request, job_id: int, body: FinishIn) -> dict:
    """A run's report on its agent's lint job's problems: `{"ledger": [...]}`, every row this run has for the job.
    Another agent's job is `404`."""
    job = conn.execute("SELECT * FROM lint_job WHERE id = ? AND agent_id = ?", (job_id, get_principal(request))).fetchone()
    if job is None:
        raise NotFound("No such lint job")
    return {"ledger": finish(conn, request, job, body)}


# --- HTTP: yours (/ui/api) ------------------------------------------------------------------------------------------------

owner_router = APIRouter()


@owner_router.get("/lint/jobs")
def get_jobs(conn: Conn) -> dict:
    return {"jobs": [job_json(r) for r in conn.execute("SELECT * FROM lint_job ORDER BY vault_id")]}


@owner_router.post("/lint/jobs", status_code=201)
def post_job(conn: Conn, body: JobIn) -> dict:
    return job_json(_save(conn, body))


@owner_router.put("/lint/jobs/{job_id}")
def put_job(conn: Conn, job_id: int, body: JobIn) -> dict:
    return job_json(_save(conn, body, job_id))


@owner_router.delete("/lint/jobs/{job_id}", status_code=204)
def delete_job(conn: Conn, job_id: int) -> Response:
    """The job and its ledger."""
    with db.write(conn):
        if conn.execute("DELETE FROM lint_job WHERE id = ?", (job_id,)).rowcount == 0:
            raise NotFound("No such lint job")
    return Response(status_code=204)
