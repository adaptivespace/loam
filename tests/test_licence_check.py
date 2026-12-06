"""scripts/licence_check.py: what counts as a licence loam may ship with, and when an exception vouches for one.
`make licences` runs it over the real lockfiles; these check its rules."""

import importlib.util
import json
from email.message import Message
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("licence_check", ROOT / "scripts" / "licence_check.py")
licences = importlib.util.module_from_spec(spec)
spec.loader.exec_module(licences)


@pytest.mark.parametrize("expression", [
    "MIT", "mit", "Apache-2.0 OR BSD-3-Clause", "(MPL-2.0 OR Apache-2.0)", "LGPL-3.0-or-later", "AGPL-3.0-only",
    "MIT AND (Apache-2.0 OR GPL-2.0-only)", "GPL-2.0-only OR MIT", "MIT AND BSD-2-Clause",
])
def test_an_expression_of_allowed_ids_is_allowed(expression):
    assert licences.allowed(expression)


@pytest.mark.parametrize("expression", [
    "", "GPL-2.0-only", "SSPL-1.0", "BUSL-1.1", "UNLICENSED", "SEE LICENSE IN LICENSE.md", "OFL-1.1",
    "MPL-2.0-no-copyleft-exception", "MIT AND GPL-2.0-only", "BSD", "Apache 2.0", "MIT or GPL-2.0-only",
    "(MIT", "MIT)", "MIT OR", "AND MIT", "Apache-2.0 WITH LLVM-exception", "GPL-2.0-or-later WITH",
])
def test_anything_else_is_not(expression):
    assert not licences.allowed(expression)


def test_a_python_packages_declaration_is_its_expression_else_its_license_field_else_its_classifiers():
    def meta(**fields) -> Message:
        m = Message()
        for name, values in fields.items():
            for value in values if isinstance(values, list) else [values]:
                m[name.replace("_", "-")] = value
        return m

    classifier = "License :: OSI Approved :: BSD License"
    assert licences.declaration(meta(License_Expression="MIT", License="BSD", Classifier=classifier)) == "MIT"
    assert licences.declaration(meta(License="BSD\n\nAll rights reserved.", Classifier=classifier)) == "BSD"
    assert licences.declaration(meta(Classifier=[classifier, "Programming Language :: Python"])) == "OSI Approved :: BSD License"
    assert licences.declaration(meta()) == ""


def test_an_exception_vouches_for_exactly_the_declaration_it_names_and_must_still_be_needed():
    exceptions = {"npm": {"font": ("OFL-1.1", "a font"), "gone": ("BSD", "removed since")},
                  "python": {"pkg": ("BSD", "read by hand: BSD-3-Clause")}}
    found = {"npm": [("app", "1.0.0", "AGPL-3.0-only"), ("font", "5.0.0", "OFL-1.1"), ("lib", "2.0.0", "(MIT OR Apache-2.0)")],
             "python": [("pkg", "1.0", "BSD")]}
    assert licences.check(found, exceptions) == ["npm gone: its exception no longer applies (gone, or it now declares "
                                                 "something else than 'BSD'); remove it, or review the package again"]
    del exceptions["npm"]["gone"]
    assert licences.check(found, exceptions) == []
    # A new version declares a licence that isn't allowed: the old exception doesn't cover it, and it is stale too.
    found["python"] = [("pkg", "2.0", "BUSL-1.1")]
    assert licences.check(found, exceptions) == [
        "python pkg 2.0: 'BUSL-1.1' isn't an allowed licence",
        "python pkg: its exception no longer applies (gone, or it now declares something else than 'BSD'); remove it, or review the package again"]
    # An exception for one ecosystem's name never vouches for the other's package of that name.
    assert licences.check({"npm": [("pkg", "1.0", "BSD")]}, {"python": {}, "npm": {}}) == ["npm pkg 1.0: 'BSD' isn't an allowed licence"]
    assert licences.check({"npm": [("x", "1", "")]}, {}) == ["npm x 1: 'no licence declared' isn't an allowed licence"]


def test_a_python_package_installed_at_another_version_or_not_at_all_is_a_problem(tmp_path):
    """The installed metadata stands for the locked version only when it is that version; one not installed has none."""
    lockfile = tmp_path / "uv.lock"
    lockfile.write_text('version = 1\n\n[[package]]\nname = "segno"\nversion = "0.0.1"\n\n'
                        '[[package]]\nname = "no-such-package-here"\nversion = "1.0"\n')
    found, problems = licences.python_packages(lockfile)
    installed = licences.metadata.version("segno")
    assert problems == [f"python segno: uv.lock pins 0.0.1, but {installed} is installed; run uv sync --frozen"]
    assert found[1] == ("no-such-package-here", "1.0", licences.NOT_INSTALLED)
    vouched = {"python": {"segno": licences.EXCEPTIONS["python"]["segno"]}}  # its BSD classifier, read by hand
    assert licences.check({"python": found}, vouched) == ["python no-such-package-here 1.0: not installed; run uv sync --frozen"]


def test_an_npm_lockfile_gives_every_package_by_its_name_the_project_included(tmp_path):
    lockfile = tmp_path / "package-lock.json"
    lockfile.write_text(json.dumps({"lockfileVersion": 3, "packages": {
        "": {"name": "web", "version": "0.0.0", "license": "AGPL-3.0-or-later"},
        "node_modules/@scope/a": {"version": "1.0.0", "license": "MIT"},
        "node_modules/b/node_modules/c": {"version": "2.0.0", "dev": True, "license": "ISC"},
        "node_modules/d": {"version": "3.0.0", "license": {"type": "MIT"}},  # an old form: read by hand
    }}))
    assert licences.npm_packages(lockfile) == [("web", "0.0.0", "AGPL-3.0-or-later"), ("@scope/a", "1.0.0", "MIT"),
                                               ("c", "2.0.0", "ISC"), ("d", "3.0.0", "")]


def test_loam_itself_declares_the_agpl():
    assert licences.declaration(licences.metadata.distribution("loam").metadata) == "AGPL-3.0-or-later"
    assert json.loads((ROOT / "web" / "package.json").read_text())["license"] == "AGPL-3.0-or-later"
    assert (ROOT / "LICENSE").read_text().startswith("                    GNU AFFERO GENERAL PUBLIC LICENSE\n                       Version 3, 19 November 2007\n")
