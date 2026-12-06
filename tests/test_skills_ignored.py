"""What a skill upload leaves out: the server's rule and the browser's (web/src/lib/skills.ts, which leaves them
out of a folder upload itself) against the same vectors, so neither drifts from the other."""

import json
from pathlib import Path

import pytest

from loam import skills

VECTORS = json.loads((Path(__file__).parent / "skills_ignored_vectors.json").read_text())


@pytest.mark.parametrize(("path", "expected"), VECTORS["files"])
def test_ignored_as_the_browser_has_it(path, expected):
    assert skills._ignored(path, False) == expected
