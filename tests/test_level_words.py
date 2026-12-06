"""A level has three names, standard, restricted and private, with one meaning each, everywhere: in what the
owner reads and in what agents are told (docs/UI.md rule 26, ADR 0066 section 11). An agent has a clearance and a run a
level, so nothing says an agent "is restricted"; and no level is "Sensitive", "Only me" or "others too". This scans every
string loam's code holds, docstrings and comments left out (they're for whoever reads the code), for those words."""

import ast
import pathlib
import re

import loam
from loam import bundle, mcp

OLD = re.compile(r"\b(?:[Uu]n)?[Rr]estricted agents?\b|\brestricts (?:an|the|this|its|a) (?:agent|run)\b|\brestricts the rest\b"
                 r"|\bmakes? (?:it|the agent) restricted\b|\brestricted by (?:its|their) access\b|\bOnly me\b|\bSensitive\b"
                 r"|, others too\b|\b(?:[Pp]rivate|[Rr]estricted), only (?:you|me)\b")


def strings(path: pathlib.Path) -> list[tuple[int, str]]:
    """Every string constant in the module but its docstrings, with its line."""
    tree = ast.parse(path.read_text())
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
            and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    return [(n.lineno, n.value) for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_no_string_names_a_level_or_an_agent_in_the_old_words():
    root = pathlib.Path(loam.__file__).parent
    modules = [p for p in sorted(root.rglob("*.py")) if "migrations" not in p.parts]
    assert len(modules) > 50
    found = [f"{p.relative_to(root)}:{line}: {m.group(0)}" for p in modules for line, text in strings(p) for m in OLD.finditer(text)]
    assert found == []


def test_the_scan_sees_the_old_words():
    """The pattern catches what the code said before an earlier change, and passes what it says now."""
    for old in ("only a restricted agent's changes it", "Reading it restricts the rest of this run", "an unrestricted agent",
                "Every agent restricted by its access", "Restricted, others too", "Private, only me", "A repository's Only me"):
        assert OLD.search(old), old
    for now in ("a run that has read restricted or private data may send only to your owner", "restricted (sensitive, but others may read it)",
                "Only you. Only agents cleared for private read it", "restricted_only", "conversation_restricted"):
        assert not OLD.search(now), now


def test_what_agents_are_told_of_the_readers_library_is_unread_not_the_inbox():
    """The Reader's library tab is Unread in the UI (the first PR): its tools and the primer say so too."""
    tools = {t.name: t for t in mcp.TOOLS}
    said = tools["list_documents"].description + str(tools["list_documents"].properties)
    assert "Unread" in said and "Inbox" not in said
    line = next(x for x in bundle.PRIMER.splitlines() if "`list_documents`" in x)
    assert "Unread" in line and "Inbox" not in line
