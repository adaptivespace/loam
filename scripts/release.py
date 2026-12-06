"""A release of loam (docs/RELEASING.md): its version, the image it publishes, and the compose.yml its GitHub
Release carries. .github/workflows/release.yml runs it on a pushed tag, before anything is installed: the standard
library only.

The version is the tag, date-based: YYYY.MM.N, N counting the month's releases from 0 (2026.11.0, 2026.11.1, then
2026.12.0). It is also the image's LOAM_REVISION, which loam checks at start (loam.config); a version is always one.

Usage:
  python3 scripts/release.py next
      The next version for this month (UTC), from the tags of this checkout (git fetch --tags first).
  python3 scripts/release.py check <tag> <owner> [<dir>]
      Stops unless <tag> is a version. Prints `version=…` and `image=…` (ghcr.io/<owner>/loam, in lower case, as the
      registry wants it), for $GITHUB_OUTPUT. With <dir>, writes <dir>/compose.yml: this checkout's, its image pinned
      to this release, so the Release's compose.yml runs the version it came with.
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
# The image compose.yml names, by tag (ADR 0038): the release pins its default to its own version and owner
IMAGE = re.compile(r"ghcr\.io/[a-z0-9-]+/loam:\$\{LOAM_VERSION:-latest\}")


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


def release_compose(text: str, image: str, tag: str) -> str:
    """compose.yml with its image's default pinned to this release: `${LOAM_VERSION:-<tag>}` of `image`."""
    pinned, n = IMAGE.subn(lambda _: f"{image}:${{LOAM_VERSION:-{tag}}}", text)
    if not n:
        raise ValueError("compose.yml names no image ghcr.io/<owner>/loam:${LOAM_VERSION:-latest} to pin")
    return pinned


def main(argv: list[str]) -> int:
    try:
        match argv:
            case ["next"]:
                tags = subprocess.run(["git", "-C", str(ROOT), "tag", "--list"], capture_output=True, text=True, check=True)
                print(following(tags.stdout.split(), datetime.now(UTC)))
            case ["check", tag, owner, *out] if len(out) <= 1:
                version(tag)
                name = image(owner)
                if out:
                    Path(out[0]).mkdir(parents=True, exist_ok=True)
                    (Path(out[0]) / "compose.yml").write_text(release_compose((ROOT / "compose.yml").read_text(), name, tag))
                print(f"version={tag}\nimage={name}")
            case _:
                print(__doc__.split("Usage:\n", 1)[1], file=sys.stderr)
                return 2
    except ValueError as e:
        print(f"release: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
