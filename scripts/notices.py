"""The licence and notice texts of what loam's image ships: the Dockerfile's notices stage collects them into
/usr/share/licenses/loam/, with loam's own LICENSE and a NOTICE that lists each component, its version, its licence (as
licence_check.py reads it) and where its texts are. A compatible licence isn't enough: MIT, BSD, ISC and Apache-2.0
want their notices to travel with the copies, and OFL-1.1 its text with the fonts.

- Each Python package installed in the image's venv: the licence files its wheel carries (PEP 639's .dist-info/licenses/,
  or LICENSE*, COPYING*, NOTICE*, AUTHORS* at the .dist-info's top). loam itself is LICENSE.
- Each npm package the SPA bundles, as the build lists them (web/vite.config.ts writes web/bundled-packages.json): the
  same names at its folder's top. The two fonts (licence_check.py's OFL-1.1 exceptions) must have the OFL's text.
- Each program named with --program (Caddy, with the LICENSE its release's tarball carries).

A package that carries no such file has its text in scripts/licence-texts/<ecosystem>-<name>.txt, copied by hand from
its source; one with neither stops the build. `check` (make licences, so CI) collects from this checkout's venv, dev
packages included (when they all have texts, the image's have), and from web's last build; it also fails on a text in
scripts/licence-texts that nothing needs any more.

Usage:
  python scripts/notices.py collect <out> --venv <venv> --web <web> [--program <name> <version> <licence> <file>]...
  uv run python scripts/notices.py check     (make licences: after make build)
"""

import argparse
import json
import re
import shutil
import sys
import sysconfig
import tempfile
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath

import licence_check  # next to this file: a script's own folder is on sys.path

ROOT = Path(__file__).resolve().parent.parent
TEXTS = ROOT / "scripts" / "licence-texts"
BUNDLED = "bundled-packages.json"  # web/vite.config.ts's list of the packages the SPA bundles, next to it
TEXT = re.compile(r"(?i)(licen[cs]es?|copying|notice|authors|copyright)([._-][\w.-]*)?")
CODE = (".js", ".mjs", ".cjs", ".ts", ".json", ".py", ".map")  # a file named like a licence that's code (license.js)
OFL = "SIL OPEN FONT LICENSE"
HEADINGS = {
    "python": "Python packages, in /opt/venv",
    "npm": "npm packages bundled in the web app, in /app/static (the fonts too)",
    "program": "Programs, in /usr/local/bin",
}


@dataclass
class Component:
    ecosystem: str  # a key of HEADINGS
    name: str
    version: str
    licence: str  # as it declares it
    texts: dict[str, Path]  # each text's name in the component's folder: the file it is

    @property
    def folder(self) -> str:
        return f"{self.ecosystem}/{self.name}@{self.version}"


def is_text(name: str) -> bool:
    return TEXT.fullmatch(name) is not None and not name.lower().endswith(CODE)


def normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def python_components(site_packages: Path, own: str) -> list[Component]:
    """Each distribution installed in site_packages but `own` (loam's), with the licence files its RECORD lists."""
    found = []
    for dist in metadata.distributions(path=[str(site_packages)]):
        if normalised(dist.metadata["Name"]) == normalised(own):
            continue
        texts = {}
        for file in dist.files or []:
            parts = PurePosixPath(file).parts
            if len(parts) < 2 or not parts[0].endswith(".dist-info"):
                continue
            if parts[1] == "licenses" and len(parts) > 2:
                texts[str(PurePosixPath(*parts[2:]))] = Path(dist.locate_file(file))
            elif len(parts) == 2 and is_text(parts[1]):
                texts[parts[1]] = Path(dist.locate_file(file))
        found.append(Component("python", dist.metadata["Name"], dist.version, licence_check.declaration(dist.metadata), texts))
    return found


def npm_components(web: Path) -> list[Component]:
    """Each package the SPA's build bundled (web/bundled-packages.json: their folders, relative to web)."""
    found = []
    for folder in json.loads((web / BUNDLED).read_text()):
        package = json.loads((web / folder / "package.json").read_text())
        licence = package["license"] if isinstance(package.get("license"), str) else ""
        texts = {f.name: f for f in sorted((web / folder).iterdir()) if f.is_file() and is_text(f.name)}
        found.append(Component("npm", package["name"], package["version"], licence, texts))
    return found


def complete(components: list[Component], texts: Path) -> tuple[list[str], set[Path]]:
    """Gives each component without a text of its own its text from `texts`, if there is one; returns the problems
    (a component with no text at all, a font without the OFL's) and the texts of `texts` used."""
    fonts = {name for name, (declared, _) in licence_check.EXCEPTIONS["npm"].items() if declared == "OFL-1.1"}
    problems, used = [], set()
    for c in components:
        own = texts / f"{c.ecosystem}-{c.name}.txt"
        if not c.texts and own.is_file():
            c.texts = {"LICENSE": own}
            used.add(own)
        if not c.texts:
            problems.append(f"{c.ecosystem} {c.name} {c.version}: carries no licence text; copy its licence from its "
                            f"source into scripts/licence-texts/{own.name}")
        elif c.ecosystem == "npm" and c.name in fonts and not any(OFL in p.read_text(errors="replace").upper() for p in c.texts.values()):
            problems.append(f"npm {c.name} {c.version}: a font without the OFL-1.1's text ({', '.join(c.texts)})")
    return problems, used


def notice(components: list[Component]) -> str:
    lines = [
        "loam: its licence, and the licences of what this image ships",
        "",
        "loam is free software under the GNU Affero General Public License, version 3 or (at your option) any later",
        "version: LICENSE, next to this file. Settings → About links to the source of the version you run.",
        "",
        "The image also ships the software below, each under its own licence, which nothing here changes: its name and",
        "version, its licence as it declares it, and the folder next to this file that holds its licence and notice texts.",
    ]
    for ecosystem, heading in HEADINGS.items():
        ours = [c for c in components if c.ecosystem == ecosystem]
        if ours:
            lines += ["", f"{heading} ({len(ours)})"]
            lines += [f"  {c.name} {c.version}: {c.licence or 'no licence declared'}  ({c.folder}/)" for c in ours]
    return "\n".join(lines) + "\n"


def write(out: Path, components: list[Component]) -> None:
    """out/LICENSE, out/NOTICE and each component's texts in out/<ecosystem>/<name>@<version>/. The checkout's file
    modes never come along (copyfile, not copy): under a umask of 077 a text would be unreadable to loam's user."""
    out.mkdir(parents=True)
    shutil.copyfile(ROOT / "LICENSE", out / "LICENSE")
    for c in components:
        for name, source in c.texts.items():
            (out / c.folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, out / c.folder / name)
    (out / "NOTICE").write_text(notice(components))


def collect(out: Path, site_packages: Path, web: Path, programs: list[list[str]],
            texts: Path = TEXTS) -> tuple[list[Component], list[str], set[Path]]:
    """Writes the notices into out, unless a component lacks its text: then nothing. Returns the components, the
    problems and the texts of `texts` (scripts/licence-texts) used."""
    own = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["name"]
    components = python_components(site_packages, own) + npm_components(web)
    components += [Component("program", name, version, licence, {"LICENSE": Path(file)}) for name, version, licence, file in programs]
    unique = {c.folder: c for c in components}  # npm can install one version of a package in two places
    components = sorted(unique.values(), key=lambda c: (list(HEADINGS).index(c.ecosystem), c.name.lower(), c.version))
    problems, used = complete(components, texts)
    problems += [f"{c.ecosystem} {c.name}: no file {p}" for c in components for p in c.texts.values() if not p.is_file()]
    if not problems:
        write(out, components)
    return components, problems, used


def site_packages(venv: Path) -> Path:
    found = sorted(venv.glob("lib/python3*/site-packages"))
    if len(found) != 1:
        raise SystemExit(f"notices: {venv} has {len(found)} site-packages folders, not one")
    return found[0]


def unused(texts: Path, used: set[Path]) -> list[str]:
    """A text of scripts/licence-texts that no package took: it would outlive what it stood in for."""
    return [f"scripts/licence-texts/{p.name}: no package needs it any more (gone, or it carries its own text now); "
            "remove it" for p in sorted(set(texts.glob("*.txt")) - used)]


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scripts/notices.py", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("collect")
    run.add_argument("out", type=Path)
    run.add_argument("--venv", type=Path, required=True)
    run.add_argument("--web", type=Path, required=True)
    run.add_argument("--program", nargs=4, action="append", default=[], metavar=("NAME", "VERSION", "LICENCE", "FILE"))
    sub.add_parser("check")
    return parser


def main(argv: list[str]) -> int:
    args = parser().parse_args(argv)
    if args.command == "collect":
        components, problems, _ = collect(args.out, site_packages(args.venv), args.web, args.program)
    else:
        if not (ROOT / "web" / BUNDLED).is_file():
            print(f"notices: no web/{BUNDLED}; make build writes it", file=sys.stderr)
            return 1
        with tempfile.TemporaryDirectory(prefix="notices-") as tmp:
            components, problems, used = collect(Path(tmp) / "notices", Path(sysconfig.get_paths()["purelib"]), ROOT / "web", [])
        problems += unused(TEXTS, used)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"FAILED: {len(problems)} notice problem(s)", file=sys.stderr)
        return 1
    counts = ", ".join(f"{sum(c.ecosystem == e for c in components)} {e}" for e in HEADINGS)
    print(f"OK: {counts} components, each with its licence text" + (f", in {args.out}" if args.command == "collect" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
