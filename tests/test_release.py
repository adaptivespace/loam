"""Releases (docs/RELEASING.md, ADR 0047), without Docker or Actions: the version a tag must be
(scripts/release.py), the licence notices the image ships (scripts/notices.py), the Dockerfile's stages as Docker reads
them, and the workflows as GitHub and the cut-over's export read them."""

import json
import re
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from loam.config import _revision

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))  # as running a script there does: notices.py imports licence_check
import notices  # noqa: E402
import release  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"


# --- The version: YYYY.MM.N --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("tag", ["2026.11.0", "2026.11.1", "2026.01.12", "2099.12.9999", "2026.12.10"])
def test_a_version_is_a_tag_loam_accepts_as_its_revision(tag):
    assert release.version(tag)
    assert _revision(tag) == tag  # LOAM_REVISION's own check, at loam's start (loam.config)


@pytest.mark.parametrize("tag", [
    "2026.11", "2026.1.0", "2026.13.0", "2026.00.0", "2026.11.01", "v2026.11.0", "2026.11.0-rc1", "2026.11.0 ",
    "1999.11.0", "2026-11-0", "2026.11.10000", "26.11.0", "", "2026.11.0\n", "2026.11.x", "20\u0662\u0666.11.0",
])
def test_anything_else_is_no_version(tag):
    with pytest.raises(ValueError, match="isn't a version: YYYY.MM.N"):
        release.version(tag)


def test_the_next_version_counts_the_months_releases_from_0():
    november = datetime(2026, 11, 18, tzinfo=UTC)
    assert release.following([], november) == "2026.11.0"
    assert release.following(["2026.10.4", "v1", "notes"], november) == "2026.11.0"
    assert release.following(["2026.11.0", "2026.11.9", "2026.11.10", "2026.10.12"], november) == "2026.11.11"  # by number
    assert release.following(["2026.11.3"], datetime(2027, 1, 1, tzinfo=UTC)) == "2027.01.0"
    with pytest.raises(ValueError, match="2026.12.0, is of a later month"):
        release.following(["2026.12.0"], november)  # a clock behind the tags never makes a version that sorts first


def test_the_image_is_the_owners_loam_in_lower_case():
    assert release.image("Some-Owner") == "ghcr.io/some-owner/loam"
    for wrong in ("", "-owner", "a/b", "owner name", "o" * 40, "owner\n"):
        with pytest.raises(ValueError, match="isn't a GitHub account"):
            release.image(wrong)


DIGEST = "sha256:" + "ab" * 32  # an image's, as the image job's build gives it


def test_the_releases_compose_runs_its_own_image_of_its_owners_by_digest():
    """By digest: a tag moved later can't change what an install runs. The tag stays before it, `:${LOAM_VERSION`, for
    2026.12.0's update.sh, which finds the image by it (image_of) and pulls it by tag."""
    text = (ROOT / "compose.yml").read_text()
    pinned = release.release_compose(text, "ghcr.io/some-owner/loam", "2026.11.0", DIGEST)
    services = yaml.safe_load(pinned)["services"]
    want = f"${{LOAM_IMAGE:-ghcr.io/some-owner/loam:${{LOAM_VERSION:-2026.11.0}}@{DIGEST}}}"
    assert services["loam"]["image"] == services["orchestrator"]["image"] == want
    changed = [(a, b) for a, b in zip(text.splitlines(), pinned.splitlines(), strict=True) if a != b]
    assert len(changed) == 2  # those two lines, nothing else
    with pytest.raises(ValueError, match="names no image"):
        release.release_compose(text.replace(":-latest}", ":-main}"), "ghcr.io/some-owner/loam", "2026.11.0", DIGEST)
    for wrong in ("", "sha256:abc", DIGEST.upper(), "latest", DIGEST + "\n"):
        with pytest.raises(ValueError, match="isn't an image's digest"):
            release.release_compose(text, "ghcr.io/some-owner/loam", "2026.11.0", wrong)


def test_check_prints_the_outputs_and_a_wrong_tag_prints_nothing_the_workflow_would_read(tmp_path):
    """release.yml appends its stdout to $GITHUB_OUTPUT: a wrong tag says why on stderr and stops the run."""
    run = lambda *args: subprocess.run([sys.executable, str(ROOT / "scripts" / "release.py"), *args], capture_output=True, text=True)
    ok = run("check", "2026.11.0", "Some-Owner", str(tmp_path / "assets"), DIGEST)
    assert (ok.returncode, ok.stdout) == (0, "version=2026.11.0\nimage=ghcr.io/some-owner/loam\n"), ok.stderr
    assert f"ghcr.io/some-owner/loam:${{LOAM_VERSION:-2026.11.0}}@{DIGEST}" in (tmp_path / "assets" / "compose.yml").read_text()
    for args in (["check", "2026.11.01", "owner"], ["check", "2026.11.0", "a/b"], ["check", "2026.11.0"], ["tag"],
                 ["check", "2026.11.0", "owner", str(tmp_path / "other")], ["check", "2026.11.0", "owner", str(tmp_path / "other"), "latest"]):
        wrong = run(*args)
        assert wrong.returncode != 0 and wrong.stdout == "" and wrong.stderr, args


# --- The steps an update needs from whoever updates: actions.txt ------------------------------------------------------

def test_every_step_is_one_line_of_plain_text():
    """install/actions/: a file per step, as update.sh prints it and Settings → About shows it. A bad one fails here,
    in its pull request, not in the release."""
    files = sorted((ROOT / release.ACTIONS).iterdir())
    assert files and all(release.step(f.name, f.read_text()) for f in files)
    for wrong in ("", "\n", "Two\nlines\n", "A tab\there"):
        with pytest.raises(ValueError, match="must be one line of plain text"):
            release.step("x.txt", wrong)
    with pytest.raises(ValueError, match="x.txt is a version, not a step"):  # update.sh and loam would read a block
        release.step("x.txt", "2026.12.1\n")


def test_actions_gives_each_step_to_the_first_release_whose_tag_has_it(tmp_path, monkeypatch, capsys):
    """A release's steps are the files of install/actions/ its tag has and the version before it hadn't, as its tag has
    them; actions.txt holds those of every release up to it, newest first, and none of a release without steps."""
    git = lambda *args: subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.org",
                                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args], check=True,
                                       capture_output=True)
    steps = tmp_path / release.ACTIONS

    def commit(tag: str, **files: str | None) -> None:
        steps.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (steps / name).unlink() if text is None else (steps / name).write_text(text)
        git("add", "-A")
        git("commit", "--allow-empty", "-qm", tag)
        git("tag", "-a", tag, "-m", tag) if tag[0].isdigit() else git("tag", tag)

    git("init", "-q")
    commit("2026.11.0", **{"first.txt": "Set 0.\n"})
    commit("2026.11.1", **{"b.txt": "Set B.\n", "a.txt": "Set A.\n"})
    commit("2026.11.2", **{"a.txt": "Set A, reworded.\n"})  # a step's text is its release's
    commit("not-a-version", **{"c.txt": "Set C.\n"})
    commit("2026.12.0", **{"b.txt": None})  # gone later: its release still has it
    commit("2026.12.1", **{"d.txt": "Set D.\n"})
    commit("2026.12.2", **{"b.txt": "Set B again.\n"})  # back after it was gone: its first release keeps it

    for tag in ("2026.12.2", "2026.12.1"):
        assert release.actions(tmp_path, tag) == (
            "2026.12.1\nSet D.\n\n2026.12.0\nSet C.\n\n2026.11.1\nSet A.\nSet B.\n\n2026.11.0\nSet 0.\n",
            [] if tag == "2026.12.2" else ["Set D."])
    assert release.actions(tmp_path, "2026.11.1")[0] == "2026.11.1\nSet A.\nSet B.\n\n2026.11.0\nSet 0.\n"
    monkeypatch.setattr(release, "ROOT", tmp_path)  # what release.yml runs: the asset, and the top of the notes
    assert release.main(["actions", "2026.11.1", str(tmp_path / "assets")]) == 0
    assert (tmp_path / "assets" / "actions.txt").read_text() == release.actions(tmp_path, "2026.11.1")[0]
    assert capsys.readouterr().out == "**Action needed** before you update to loam 2026.11.1:\n\n- Set A.\n- Set B.\n\n"
    assert release.main(["actions", "2026.11.2", str(tmp_path / "assets")]) == 0 and capsys.readouterr().out == ""
    assert release.actions(tmp_path, "2026.12.2")[1] == []
    with pytest.raises(ValueError, match="this checkout has no tag 2026.12.3"):
        release.actions(tmp_path, "2026.12.3")
    commit("2026.12.3", **{"e.txt": "Two\nlines\n"})
    with pytest.raises(ValueError, match="install/actions/e.txt must be one line of plain text"):
        release.actions(tmp_path, "2026.12.3")


def test_the_release_ships_actions_txt_and_its_own_steps_top_its_notes(tmp_path):
    """release.yml: the release job checks out every tag, writes actions.txt beside the other assets and this release's
    steps first into its notes, which the Release step then appends to."""
    job = yaml.safe_load((WORKFLOWS / "release.yml").read_text())["jobs"]["release"]
    assert job["steps"][0]["with"]["fetch-depth"] == 0
    steps = {s.get("name"): s["run"] for s in job["steps"] if "run" in s}
    assert 'python3 scripts/release.py actions "$TAG" "$dir" >"$RUNNER_TEMP/notes.md"\n' in steps["Assets"]
    assert 'cat >>"$RUNNER_TEMP/notes.md" <<EOF\n' in steps["Release"] and ' >"$RUNNER_TEMP/notes.md"' not in steps["Release"]
    assert "actions.txt" in re.search(r"^assets=\(.*$", steps["Release"], re.M)[0]
    wrong = subprocess.run([sys.executable, str(ROOT / "scripts" / "release.py"), "actions", "2099.12.0", str(tmp_path)],
                           capture_output=True, text=True)
    assert wrong.returncode == 1 and wrong.stdout == "" and "this checkout has no tag 2099.12.0" in wrong.stderr


# --- The notices -------------------------------------------------------------------------------------------------------

def dist(site: Path, name: str, version: str, files: dict[str, str], licence: str = "MIT") -> None:
    """An installed distribution as a wheel leaves it: its .dist-info with METADATA and a RECORD that lists its files."""
    info = site / f"{name.replace('-', '_')}-{version}.dist-info"
    paths = {"METADATA": f"Metadata-Version: 2.4\nName: {name}\nVersion: {version}\nLicense-Expression: {licence}\n",
             "top_level.txt": name, **files}
    for path, text in paths.items():
        (info / path).parent.mkdir(parents=True, exist_ok=True)
        (info / path).write_text(text)
    (info / "RECORD").write_text("".join(f"{info.name}/{p},,\n" for p in [*paths, "RECORD"]))


def package(web: Path, folder: str, name: str, version: str, files: dict[str, str], licence: str = "MIT") -> str:
    (web / folder).mkdir(parents=True)
    (web / folder / "package.json").write_text(json.dumps({"name": name, "version": version, "license": licence}))
    for path, text in files.items():
        (web / folder / path).write_text(text)
    return folder


@pytest.fixture
def shipped(tmp_path):
    """A venv's site-packages and a web build with one of each kind of package; texts: scripts/licence-texts' stand-in."""
    site, web, texts = tmp_path / "site-packages", tmp_path / "web", tmp_path / "texts"
    texts.mkdir()
    dist(site, "alpha", "1.0", {"licenses/LICENSE": "alpha's MIT", "licenses/docs/NOTICE": "alpha's notice"})  # PEP 639
    dist(site, "beta-pkg", "2.0", {"LICENSE.txt": "beta's BSD", "AUTHORS": "beta's authors", "entry_points.txt": ""}, "BSD")
    dist(site, "loam", "0.1.0", {"licenses/LICENSE": "loam's AGPL"}, "AGPL-3.0-or-later")  # loam itself: LICENSE
    folders = [
        package(web, "node_modules/@scope/a", "@scope/a", "1.0.0", {"LICENSE": "a's MIT", "license.js": "code", "README.md": ""}),
        package(web, "node_modules/b/node_modules/c", "c", "3.0.0", {"LICENSE.md": "c's ISC"}, "ISC"),
        package(web, "node_modules/@fontsource/dm-sans", "@fontsource/dm-sans", "5.3.0",
                {"LICENSE": "Copyright The DM Sans Project Authors\nSIL Open Font License, Version 1.1"}, "OFL-1.1"),
    ]
    (web / notices.BUNDLED).write_text(json.dumps(folders))
    return tmp_path


def collect(root: Path, programs=()):
    return notices.collect(root / "out", root / "site-packages", root / "web", list(programs), root / "texts")


def test_the_notices_hold_every_shipped_packages_texts_and_a_notice_that_lists_them(shipped):
    caddy = shipped / "caddy-LICENSE"
    caddy.write_text("Apache License 2.0")
    components, problems, used = collect(shipped, [["caddy", "2.11.9", "Apache-2.0", str(caddy)]])
    assert (problems, used) == ([], set())
    out = shipped / "out"
    texts = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert texts == ["LICENSE", "NOTICE", "npm/@fontsource/dm-sans@5.3.0/LICENSE", "npm/@scope/a@1.0.0/LICENSE", "npm/c@3.0.0/LICENSE.md",
                     "program/caddy@2.11.9/LICENSE", "python/alpha@1.0/LICENSE", "python/alpha@1.0/docs/NOTICE",
                     "python/beta-pkg@2.0/AUTHORS", "python/beta-pkg@2.0/LICENSE.txt"]
    assert (out / "python/alpha@1.0/docs/NOTICE").read_text() == "alpha's notice"
    assert (out / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()  # loam's own, not its dist-info's copy
    notice = (out / "NOTICE").read_text()
    assert "GNU Affero General Public License, version 3" in notice and "loam 0.1.0" not in notice  # its own dist is LICENSE
    listed = [line.strip() for line in notice.splitlines() if line.startswith("  ")]
    assert listed == ["alpha 1.0: MIT  (python/alpha@1.0/)", "beta-pkg 2.0: BSD  (python/beta-pkg@2.0/)",
                      "@fontsource/dm-sans 5.3.0: OFL-1.1  (npm/@fontsource/dm-sans@5.3.0/)",
                      "@scope/a 1.0.0: MIT  (npm/@scope/a@1.0.0/)", "c 3.0.0: ISC  (npm/c@3.0.0/)",
                      "caddy 2.11.9: Apache-2.0  (program/caddy@2.11.9/)"]
    assert [c.name for c in components] == ["alpha", "beta-pkg", "@fontsource/dm-sans", "@scope/a", "c", "caddy"]


def test_a_package_without_its_text_stops_the_build_until_scripts_licence_texts_has_it(shipped):
    dist(shipped / "site-packages", "gamma", "3.1", {}, "ISC")
    _, problems, _ = collect(shipped)
    assert problems == ["python gamma 3.1: carries no licence text; copy its licence from its source into "
                        "scripts/licence-texts/python-gamma.txt"]
    assert not (shipped / "out").exists()  # nothing half-written
    (shipped / "texts" / "python-gamma.txt").write_text("gamma's ISC, from its source")
    (shipped / "texts" / "python-delta.txt").write_text("a package gone since")
    components, problems, used = collect(shipped)
    assert problems == [] and used == {shipped / "texts" / "python-gamma.txt"}
    assert (shipped / "out" / "python" / "gamma@3.1" / "LICENSE").read_text() == "gamma's ISC, from its source"
    assert notices.unused(shipped / "texts", used) == [
        "scripts/licence-texts/python-delta.txt: no package needs it any more (gone, or it carries its own text now); remove it"]


def test_a_font_needs_the_ofls_text_and_a_program_its_licence_file(shipped):
    (shipped / "web/node_modules/@fontsource/dm-sans/LICENSE").write_text("Copyright The DM Sans Project Authors")
    _, problems, _ = collect(shipped, [["caddy", "2.11.9", "Apache-2.0", str(shipped / "nowhere")]])
    assert problems == ["npm @fontsource/dm-sans 5.3.0: a font without the OFL-1.1's text (LICENSE)",
                        f"program caddy: no file {shipped / 'nowhere'}"]


def test_the_real_texts_stand_in_only_for_packages_that_carry_none():
    """scripts/licence-texts: each a package's own text, copied by hand, for a package uv.lock pins without one."""
    locked = {p["name"] for p in __import__("tomllib").loads((ROOT / "uv.lock").read_text())["package"]}
    for text in sorted(notices.TEXTS.glob("*")):
        ecosystem, _, name = text.stem.partition("-")
        assert text.suffix == ".txt" and ecosystem == "python" and name in locked, text.name
        assert "from its source" in text.read_text() or "from the head of" in text.read_text()  # says where it came from


# --- The Dockerfile ----------------------------------------------------------------------------------------------------

def instructions(path: Path) -> list[tuple[str, str]]:
    """The Dockerfile's instructions as Docker reads them: continued lines joined, comments dropped."""
    lines = (line.strip() for line in re.sub(r"\\\n", " ", path.read_text()).splitlines())
    return [(word.upper(), rest.strip()) for line in lines if line and not line.startswith("#")
            for word, _, rest in [line.partition(" ")]]


def stages(path: Path) -> dict[str, list[tuple[str, str]]]:
    """Each stage's FROM line and instructions, by its name (the last, unnamed one, as "")."""
    found, name = {}, None
    for word, rest in instructions(path):
        if word == "FROM":
            name = rest.split(" AS ")[1] if " AS " in rest else ""
            found[name] = []
        if name is not None:
            found[name].append((word, rest))
    return found


DOCKERFILE = ROOT / "Dockerfile"


def test_nothing_after_loam_revision_adds_a_layer():
    """scripts/deploy.sh tells new code from a new commit by the image's layers (same_code): two commits that change
    nothing else must build the same ones, so after the ARG only instructions that add none."""
    steps = instructions(DOCKERFILE)
    at = steps.index(("ARG", 'LOAM_REVISION=""'))
    assert [w for w, _ in steps[at + 1:]] == ["ENV", "LABEL", "USER", "EXPOSE", "CMD"]


def test_the_image_ships_the_notices_its_build_collected_before_loam_revision():
    found = stages(DOCKERFILE)
    final = found[""]
    assert final[0] == ("FROM", "app")  # the app stage as it is, then the notices, then only LOAM_REVISION's metadata
    assert final[1] == ("COPY", "--from=notices /notices /usr/share/licenses/loam")
    assert final[2] == ("ARG", 'LOAM_REVISION=""')
    # Files only, the same for every architecture: the SPA and the notices build on the build machine's own platform
    assert found["web"][0] == ("FROM", "--platform=$BUILDPLATFORM node:24-slim AS web")
    assert ("RUN", "npm ci --ignore-scripts") in found["web"]  # no dependency's code runs at install, as in CI and make build
    assert found["notices"][0] == ("FROM", "--platform=$BUILDPLATFORM python:3.13-slim AS notices")


def test_the_notices_stage_runs_the_collector_on_what_it_copied_in():
    """The RUN's arguments are the ones scripts/notices.py takes, and every path it reads is copied into the stage."""
    steps = stages(DOCKERFILE)["notices"]
    [run] = [rest for word, rest in steps if word == "RUN"]
    command = shlex.split(run.split(" && ")[0])
    assert command[:2] == ["python", "scripts/notices.py"]
    version = re.search(r"^ARG CADDY_VERSION=(\S+)$", DOCKERFILE.read_text(), re.M)[1]
    args = notices.parser().parse_args([a.replace("$CADDY_VERSION", version) for a in command[2:]])
    assert (args.command, args.out, args.venv, args.web) == ("collect", Path("/notices"), Path("/venv"), Path("web"))
    assert args.program == [["caddy", version, "Apache-2.0", "/caddy/LICENSE"]]
    copies = [rest for word, rest in steps if word == "COPY"]
    assert copies == [
        "--from=app /opt/venv /venv",  # the image's own venv, installed for its architecture
        "--from=web /web/node_modules ./web/node_modules",
        f"--from=web /web/{notices.BUNDLED} ./web/",
        "--from=caddy /caddy/LICENSE /caddy/LICENSE",
        "LICENSE pyproject.toml ./",
        "scripts/notices.py scripts/licence_check.py ./scripts/",
        "scripts/licence-texts ./scripts/licence-texts",
    ]
    # the web stage's build writes the list the collector reads (web/vite.config.ts), and the caddy stage the licence
    assert f"'{notices.BUNDLED}'" in (ROOT / "web" / "vite.config.ts").read_text()
    assert any("tar -xzf /caddy.tar.gz -C /caddy --no-same-owner LICENSE" in rest for _, rest in stages(DOCKERFILE)["caddy"])
    assert ("ARG", "CADDY_VERSION") in stages(DOCKERFILE)["caddy"]


# --- The workflows -----------------------------------------------------------------------------------------------------

def hosted(line: str) -> bool:
    """The cut-over's export rule (loam-private, cutover/export-tree.sh), as it reads a runs-on: on one line, each label
    GitHub's (ubuntu-*, macos-*, windows-*). Anything else is refused, an expression or a list over lines too."""
    value = line.split("runs-on:", 1)[1].split("#", 1)[0]
    labels = [label.strip() for label in re.sub(r"[\[\]\"']", "", value).split(",") if label.strip()]
    return bool(labels) and all(label.startswith(("ubuntu-", "macos-", "windows-")) for label in labels)


def runs_on(folder: Path) -> dict[str, list[str]]:
    return {p.name: re.findall(r"^[ \t-]*runs-on:.*$", p.read_text(), re.M) for p in sorted(folder.glob("*.yml"))}


def test_release_runs_only_on_githubs_runners_with_pinned_actions_and_no_secret():
    text = (WORKFLOWS / "release.yml").read_text()
    workflow = yaml.safe_load(text)
    assert workflow[True] == {"push": {"tags": ["[0-9]*"]}}  # YAML reads the key `on` as true
    assert workflow["permissions"] == {} and workflow["concurrency"]["cancel-in-progress"] is False
    jobs = workflow["jobs"]
    assert {name: job["permissions"] for name, job in jobs.items()} == {
        "image": {"contents": "read", "packages": "write", "id-token": "write"},
        "release": {"contents": "write", "packages": "read", "id-token": "write"},  # SHA256SUMS signed keyless
    }
    assert jobs["image"]["if"] == "${{ !github.event.repository.private }}" and jobs["release"]["needs"] == "image"
    assert all(hosted(line) for line in runs_on(WORKFLOWS)["release.yml"]) and len(runs_on(WORKFLOWS)["release.yml"]) == 2
    uses = [step["uses"] for job in jobs.values() for step in job["steps"] if "uses" in step]
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", u) for u in uses), uses
    assert "secrets." not in text and "adaptivespace" not in text  # the run's own token only; no owner by name
    assert "${{ github.repository_owner }}" in text


def test_the_tag_is_checked_before_anything_is_built_and_becomes_loam_revision():
    steps = yaml.safe_load((WORKFLOWS / "release.yml").read_text())["jobs"]["image"]["steps"]
    ids = [s.get("id") or s.get("name") or s["uses"].split("@")[0] for s in steps]
    assert ids.index("version") < ids.index("On main") < ids.index("Not released yet") < ids.index("build") < ids.index("Sign (cosign, keyless)")
    released = steps[ids.index("Not released yet")]  # a published Release ("false") stops it; none, or a draft, doesn't
    assert '--json isDraft --jq .isDraft 2>/dev/null)" != false ] ||' in released["run"]
    assert released["env"]["TAG"] == "${{ steps.version.outputs.version }}"
    version = steps[ids.index("version")]
    assert version["run"] == 'python3 scripts/release.py check "$TAG" "$OWNER" >>"$GITHUB_OUTPUT"'
    assert version["env"] == {"TAG": "${{ github.ref_name }}", "OWNER": "${{ github.repository_owner }}"}
    build = steps[ids.index("build")]["with"]
    assert build["build-args"] == "LOAM_REVISION=${{ steps.version.outputs.version }}"
    assert build["platforms"] == "linux/amd64,linux/arm64" and build["push"] is True and "sbom" not in build
    # the SBOM's scanner by digest, and only the version's tag: :latest moves after the signature is verified
    assert re.fullmatch(r"type=sbom,generator=docker/buildkit-syft-scanner:[\d.]+@sha256:[0-9a-f]{64}", build["attests"])
    assert build["tags"] == "${{ steps.version.outputs.image }}:${{ steps.version.outputs.version }}"
    sign = steps[ids.index("Sign (cosign, keyless)")]["run"].splitlines()
    assert [i for i, line in enumerate(sign) if "cosign\" sign " in line or "cosign\" verify " in line or "imagetools create" in line] == [3, 4, 6]
    assert sign[-1] == 'docker buildx imagetools create -t "$IMAGE:latest" "$IMAGE@$DIGEST"'


def test_every_workflow_runs_on_githubs_runners_as_the_cut_overs_export_requires():
    """CI is on GitHub's runners: on a self-hosted one a public repository's pull requests would run anyone's
    code, and the cut-over's export refuses any runs-on but GitHub's."""
    found = runs_on(WORKFLOWS)
    assert set(found) == {"gate.yml", "personal.yml", "release.yml", "runtime-check.yml"} and all(found.values()), found
    assert all(hosted(line) for lines in found.values() for line in lines), found


def test_the_shards_of_the_python_suite_hold_every_test_once():
    """--shard=I/N (tests/conftest.py), as CI's test-py jobs run it: N parts, about equal, every test in exactly one."""
    def collected(*args):
        run = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", __file__,
                              *args], capture_output=True, text=True, cwd=ROOT)
        return run.returncode, [line for line in run.stdout.splitlines() if "::" in line]

    code, every = collected()
    assert code == 0 and len(every) > 30, every
    parts = [collected(f"--shard={i}/3") for i in (1, 2, 3)]
    assert all(code == 0 for code, _ in parts)
    assert sorted(test for _, part in parts for test in part) == sorted(every)
    assert max(len(part) for _, part in parts) - min(len(part) for _, part in parts) <= 1
    for wrong in ("4/3", "0/3", "3", "1/0", "a/b"):
        assert collected(f"--shard={wrong}")[0] == pytest.ExitCode.USAGE_ERROR, wrong


@pytest.mark.parametrize("line,ok", [
    ("    runs-on: ubuntu-24.04", True), ("    runs-on: [ubuntu-24.04]", True), ("  - runs-on: macos-15 # a note", True),
    ("    runs-on: [self-hosted, titan]", False), ("    runs-on: ${{ matrix.os }}", False), ("    runs-on:", False),
    ("    runs-on: [ubuntu-24.04, self-hosted]", False), ("    runs-on: *runner", False),
])
def test_the_export_rule_as_this_file_reads_it(line, ok):
    assert hosted(line) is ok
