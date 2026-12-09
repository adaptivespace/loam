"""A release of loam (docs/RELEASING.md): its version, the image it publishes, and the compose.yml its GitHub
Release carries. .github/workflows/release.yml runs it on a pushed tag, before anything is installed: the standard
library only.

The version is the tag, date-based: YYYY.MM.N, N counting the month's releases from 0 (2026.11.0, 2026.11.1, then
2026.12.0). It is also the image's LOAM_REVISION, which loam checks at start (loam.config); a version is always one.

Usage:
  python3 scripts/release.py next
      The next version for this month (UTC), from the tags of this checkout (git fetch --tags first).
  python3 scripts/release.py check <tag> <owner> [<dir> <digest>]
      Stops unless <tag> is a version. Prints `version=…` and `image=…` (ghcr.io/<owner>/loam, in lower case, as the
      registry wants it), for $GITHUB_OUTPUT. With <dir> and the image's <digest> (sha256:…), writes <dir>/compose.yml:
      this checkout's, its image pinned to this release by that digest, so the Release's compose.yml runs the image it
      came with, whatever its tag points at later.
  python3 scripts/release.py actions <tag> <dir>
      Writes <dir>/actions.txt: the steps an update needs from whoever updates, of every release up to <tag>, from the
      tags of this checkout (all of them: a checkout with its whole history). Prints <tag>'s own, for its notes.

actions.txt (update.sh prints it; loam reads it too, #43): a block per release that has steps, newest first, blocks
separated by one empty line. A block's first line is the version, each line after it one step. A step is a file of
install/actions/, one line of plain text that isn't a version, and belongs to the first release whose tag has it: in
the tag's tree, and in no earlier version's.
"""

import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# staff-engineer: the year from 2000 to 2099 and at most 9,999 releases a month; both far beyond any need, and a version
# stays 12 characters at most, well within LOAM_REVISION's 64.
VERSION = re.compile(r"(20[0-9][0-9])\.(0[1-9]|1[0-2])\.(0|[1-9][0-9]{0,3})")  # ASCII digits: \d takes any script's
OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")  # a GitHub account's name
# The image compose.yml names, by tag (ADR 0038): the release pins its default to its own version, owner and digest
IMAGE = re.compile(r"ghcr\.io/[a-z0-9-]+/loam:\$\{LOAM_VERSION:-latest\}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")  # an image's, as build-push-action gives it
ACTIONS = "install/actions"  # a file per step an update needs from whoever updates (docs/RELEASING.md)


def version(tag: str) -> tuple[int, int, int]:
    """A tag's (year, month, n); ValueError when it isn't a version."""
    if not (m := VERSION.fullmatch(tag)):
        raise ValueError(f"tag {tag!r} isn't a version: YYYY.MM.N, e.g. 2026.11.0 (N from 0, no leading zero)")
    return int(m[1]), int(m[2]), int(m[3])


def image(owner: str) -> str:
    if not OWNER.fullmatch(owner):
        raise ValueError(f"{owner!r} isn't a GitHub account")
    return f"ghcr.io/{owner.lower()}/loam"


def following(tags: list[str], today: datetime) -> str:
    """The version after the newest of `tags` this month, or the month's first. Tags that aren't versions don't count;
    a version of a later month stops it, as the next would sort before it."""
    month = (today.year, today.month)
    versions = sorted(version(t) for t in tags if VERSION.fullmatch(t))
    if versions and versions[-1][:2] > month:
        raise ValueError(f"the newest release, {'.'.join(map(str, versions[-1]))}, is of a later month than {month[0]}.{month[1]:02}")
    n = max((v[2] + 1 for v in versions if v[:2] == month), default=0)
    return f"{month[0]}.{month[1]:02}.{n}"


def release_compose(text: str, image: str, tag: str, digest: str) -> str:
    """compose.yml with its image's default pinned to this release: `${LOAM_VERSION:-<tag>}@<digest>` of `image`. The
    digest decides what runs (Docker ignores a tag beside one); the tag stays for the update.sh of 2026.12.0, which
    finds the image by `:${LOAM_VERSION` (image_of, ADR 0048) and pulls it by tag."""
    if not DIGEST.fullmatch(digest):
        raise ValueError(f"{digest!r} isn't an image's digest, sha256:<64 hex digits>")
    pinned, n = IMAGE.subn(lambda _: f"{image}:${{LOAM_VERSION:-{tag}}}@{digest}", text)
    if not n:
        raise ValueError("compose.yml names no image ghcr.io/<owner>/loam:${LOAM_VERSION:-latest} to pin")
    return pinned


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def step(name: str, text: str) -> str:
    """A step's file as actions.txt holds it: one line of plain text. ValueError for anything else, which would break
    the blocks."""
    line = text.strip()
    if not line or not line.isprintable():
        raise ValueError(f"{name} must be one line of plain text: the step, as update.sh prints it")
    if VERSION.fullmatch(line):  # read as the next block's version; in a tag, it would break every later actions.txt
        raise ValueError(f"{name} is a version, not a step")
    return line


def steps_at(repo: Path, tag: str) -> dict[str, str]:
    """The steps in install/actions/ at a tag: {path: step}."""
    paths = filter(None, git(repo, "ls-tree", "-z", "--name-only", tag, f"{ACTIONS}/").split("\0"))
    return {path: step(path, git(repo, "show", f"{tag}:{path}")) for path in paths}


def actions(repo: Path, tag: str) -> tuple[str, list[str]]:
    """actions.txt of the release `tag`, and its own steps. A release's steps are the files of install/actions/ its tag
    has and no version before it had, in the order of their names, as its tag has them."""
    upto = version(tag)
    tags = sorted((t for t in git(repo, "tag", "--list").split() if VERSION.fullmatch(t) and version(t) <= upto), key=version)
    if not tags or tags[-1] != tag:
        raise ValueError(f"this checkout has no tag {tag}")
    blocks, seen = {}, set()
    for t in tags:
        now = steps_at(repo, t)
        if new := [now[p] for p in sorted(now.keys() - seen)]:
            blocks[t] = new
        seen |= now.keys()
    text = "\n\n".join("\n".join([t, *blocks[t]]) for t in reversed(blocks))
    return text + "\n" if text else "", blocks.get(tag, [])


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["next"]:
                print(following(git(ROOT, "tag", "--list").split(), datetime.now(UTC)))
            case ["check", tag, owner, *out] if len(out) in (0, 2):
                version(tag)
                name = image(owner)
                if out:
                    compose = release_compose((ROOT / "compose.yml").read_text(), name, tag, out[1])
                    Path(out[0]).mkdir(parents=True, exist_ok=True)
                    (Path(out[0]) / "compose.yml").write_text(compose)
                print(f"version={tag}\nimage={name}")
            case ["actions", tag, out]:
                text, own = actions(ROOT, tag)
                Path(out).mkdir(parents=True, exist_ok=True)
                (Path(out) / "actions.txt").write_text(text)
                if own:  # the top of the Release's notes
                    print(f"**Action needed** before you update to loam {tag}:\n")
                    print("".join(f"- {s}\n" for s in own))
            case _:
                print(__doc__.split("Usage:\n", 1)[1], file=sys.stderr)
                return 2
    except (ValueError, subprocess.CalledProcessError) as e:
        print(f"release: {e}", file=sys.stderr)
        if isinstance(e, subprocess.CalledProcessError):
            print(e.stderr, end="", file=sys.stderr)  # git's own words
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
