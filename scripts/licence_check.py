"""Every dependency's licence is one loam (AGPL-3.0-or-later) may ship with: each Python package uv.lock pins, as
installed (uv.lock records no licence; the installed metadata of the locked version does), and each npm package
web/package-lock.json pins (its `license` field). Dev dependencies too, by design: Vite bundles some of npm's into the
SPA (Svelte's runtime), so "dev" doesn't mean "doesn't ship", and checking them all is simpler than proving which do.
extension/kindle has no dependencies and no lockfile; a lockfile there would be read too.

A package passes when its declared licence is an SPDX expression ALLOWED satisfies, or when EXCEPTIONS names it with
exactly that declaration: someone read its licence and wrote down why it's fine. An exception that no longer matches
(the package gone, or declaring something else since an update) fails too, so the list never outlives what it vouched for.

Usage: uv run python scripts/licence_check.py   (make licences; make test-gate runs it, and so CI)
"""

import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOT_INSTALLED = "(not installed)"

# SPDX ids a dependency of loam may have: permissive ones, and the copyleft ones AGPL-3.0 combines with (the FSF's
# GPLv3-compatible licences; AGPL-3.0 §13 and GPL-3.0 §13 let the two combine). Not GPL-2.0-only, not MPL-2.0's
# no-copyleft-exception variant, not OFL-1.1 (a font's licence: by exception, per font).
ALLOWED = frozenset({
    "0BSD", "MIT", "MIT-0", "ISC", "BSD-2-Clause", "BSD-3-Clause", "Zlib", "Apache-2.0", "PSF-2.0",
    "MPL-2.0",
    "LGPL-2.0-or-later", "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0-only", "LGPL-3.0-or-later",
    "GPL-2.0-or-later", "GPL-3.0-only", "GPL-3.0-or-later", "AGPL-3.0-only", "AGPL-3.0-or-later",
})

# Packages whose declaration isn't an allowed SPDX expression, each read by hand: {name: (its declaration, why it's fine)}.
# The declaration is what the check prints for it; a new version that declares anything else is checked again.
EXCEPTIONS = {
    "python": {
        "authres": ("Apache 2.0", "Apache-2.0: its COPYING is the Apache License 2.0"),
        "chardet": ("LGPL", "LGPL-2.1-or-later: its LICENSE is the LGPL 2.1, its classifier LGPLv2+; readability-lxml's"),
        "colorama": (NOT_INSTALLED, "BSD-3-Clause, and Windows only (click's dependency there): never in the Linux image"),
        "cssselect": ("BSD", "BSD-3-Clause: its LICENSE is the three-clause text"),
        "defusedxml": ("PSFL", "PSF-2.0: its LICENSE is the Python Software Foundation License 2"),
        "dkimpy": ("BSD-like", "Zlib: its LICENSE is the zlib licence's text"),
        "libpass": ("BSD", "BSD-3-Clause (passlib's) plus Beerware, ISC-style and CC-BY (EFF wordlists) parts; a dev "
                            "dependency, Radicale's, never in the image"),
        "pyspf": ("Python Software Foundation License", "PSF-2.0, as its metadata and classifier say; no licence file"),
        "python-dateutil": ("Dual License", "Apache-2.0 AND BSD-3-Clause: its LICENSE says both apply"),
        "radicale": ("GNU GPL v3", "GPL-3.0-or-later: its COPYING.md is the GPL 3; a dev dependency, the tests' CalDAV server"),
        "segno": ("OSI Approved :: BSD License", "BSD-3-Clause: its LICENSE is the three-clause text"),
        "vobject": ("Apache", "Apache-2.0: its LICENSE-2.0.txt is the Apache License 2.0"),
    },
    "npm": {
        # A font is a separate file the SPA serves, not code combined with loam's: OFL-1.1 lets it be bundled with any
        # software, and the FSF counts it free (fine to distribute alongside GPL software).
        "@fontsource/dm-sans": ("OFL-1.1", "a font (DM Sans), served as its own file"),
        "@fontsource/eb-garamond": ("OFL-1.1", "a font (EB Garamond), served as its own file"),
    },
}


def allowed(expression: str) -> bool:
    """Whether an SPDX licence expression lets loam ship the package: `A OR B` when either is allowed, `A AND B` when
    both are, `A WITH e` only when that pair is itself in ALLOWED. Ids match in any case, operators in capitals only, as
    SPDX says. Anything that isn't such an expression ("BSD", "Apache 2.0", a licence's text) is not allowed."""
    tokens = re.findall(r"[()]|[^\s()]+", expression)
    ids = {i.lower() for i in ALLOWED}
    at = 0

    def take() -> str:
        nonlocal at
        if at == len(tokens):
            raise ValueError("ends early")
        at += 1
        return tokens[at - 1]

    def either() -> bool:
        ok = both()
        while at < len(tokens) and tokens[at] == "OR":
            take()
            ok = both() or ok  # both() first: it reads its tokens whatever ok is
        return ok

    def both() -> bool:
        ok = one()
        while at < len(tokens) and tokens[at] == "AND":
            take()
            ok = one() and ok
        return ok

    def one() -> bool:
        token = take()
        if token == "(":
            ok = either()
            if take() != ")":
                raise ValueError("unclosed")
            return ok
        if token in (")", "AND", "OR", "WITH"):
            raise ValueError(token)
        if at < len(tokens) and tokens[at] == "WITH":
            take()
            token = f"{token} WITH {take()}"
        return token.lower() in ids

    try:
        return either() and at == len(tokens)
    except ValueError:
        return False


def declaration(meta) -> str:
    """A Python package's licence as its metadata declares it: the SPDX License-Expression (PEP 639), else the License
    field's first line, else its License classifiers."""
    if expression := (meta.get("License-Expression") or "").strip():
        return expression
    if lines := (meta.get("License") or "").strip().splitlines():
        return lines[0].strip()
    return "; ".join(c.removeprefix("License :: ") for c in meta.get_all("Classifier") or [] if c.startswith("License ::"))


def python_packages(lockfile: Path) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(name, version, declaration) for each package the lockfile pins, read from the installed one; and the problems:
    an installed version that isn't the locked one (a stale venv would check the wrong licence)."""
    found, problems = [], []
    for package in tomllib.loads(lockfile.read_text())["package"]:
        name, version = package["name"], package.get("version", "")
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            found.append((name, version, NOT_INSTALLED))
            continue
        if dist.version != version:
            problems.append(f"python {name}: uv.lock pins {version}, but {dist.version} is installed; run uv sync --frozen")
        found.append((name, version, declaration(dist.metadata)))
    return found, problems


def npm_packages(lockfile: Path) -> list[tuple[str, str, str]]:
    """(name, version, declaration) for each package of an npm lockfile (v2 or v3), the project's own included."""
    packages = json.loads(lockfile.read_text())["packages"]
    return [(p.get("name", "") if not path else path.rpartition("node_modules/")[2], p.get("version", ""),
             p["license"] if isinstance(p.get("license"), str) else "") for path, p in packages.items()]


def check(found: dict[str, list[tuple[str, str, str]]], exceptions: dict[str, dict[str, tuple[str, str]]]) -> list[str]:
    """The problems with these packages ({ecosystem: [(name, version, declaration)]}), one line each; none when all pass."""
    problems, used = [], set()
    for ecosystem, packages in found.items():
        for name, version, declared in packages:
            vouched = exceptions.get(ecosystem, {}).get(name)
            if vouched and vouched[0] == declared:
                used.add((ecosystem, name))
            elif declared == NOT_INSTALLED:
                problems.append(f"{ecosystem} {name} {version}: not installed; run uv sync --frozen")
            elif not allowed(declared):
                problems.append(f"{ecosystem} {name} {version}: {declared or 'no licence declared'!r} isn't an allowed licence")
    for ecosystem, vouched in exceptions.items():
        for name in sorted(vouched.keys() - {n for e, n in used if e == ecosystem}):
            problems.append(f"{ecosystem} {name}: its exception no longer applies (gone, or it now declares something "
                            f"else than {vouched[name][0]!r}); remove it, or review the package again")
    return problems


def main() -> int:
    python, problems = python_packages(ROOT / "uv.lock")
    lockfiles = [ROOT / "web" / "package-lock.json", *sorted((ROOT / "extension").glob("*/package-lock.json"))]
    found = {"python": python, "npm": [p for lockfile in lockfiles for p in npm_packages(lockfile)]}
    problems += check(found, EXCEPTIONS)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"FAILED: {len(problems)} licence problem(s). A licence AGPL-3.0 allows goes into ALLOWED; otherwise read the "
              "package's licence and add it to EXCEPTIONS with why, in scripts/licence_check.py", file=sys.stderr)
        return 1
    print(f"OK: {len(python)} Python and {len(found['npm'])} npm packages, each under a licence loam may ship with "
          f"({sum(map(len, EXCEPTIONS.values()))} by exception)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
