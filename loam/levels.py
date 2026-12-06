"""Information levels (ADR 0066): what may go where. Part 1's first step: every source has a level, and changing
one takes a fresh code (ADR 0061). Its second: each agent has a clearance and reads nothing above it. Its third: a run
has a level (agent_run.level, loam.agents.level_of), and every gate lets it write only to destinations at that level or
above (loam.agents.check_level, `403 level`); messages go only to you above `standard`. Its fourth: that level is what
the run actually read, from what its bundle hands it (loam.runs) and every read after (loam.tokens.READS).

- **Three levels, ordered:** `standard` < `restricted` < `private`. `private`: only you read it. `restricted`: sensitive,
  but others may read it. `standard`: not sensitive. `rank` is a level's place in `LEVELS`.
- **Where each source keeps its level:**
  - a vault: its `config.level` (loam.integrations.vault);
  - a gateway account (a mailbox, a Mattermost account): `account.level` (loam.gateway);
  - a GitHub repository: `integration_source.level` for a private one, `restricted` or `private`; a public one is
    `standard`, GitHub's fact (loam.integrations.github.level);
  - a calendar: `integration_source.level`;
  - loam's own (`OWN`): goals, contacts, the reading library, and your profile, which has two: what reading it counts
    as (`profile_read`, `restricted`) and what it is as a destination (`profile_write`, `private`: any run may keep
    memory about you there). On the owner's row (`own`), changed in Settings → Who can see what
    (loam.integrations.api's `/levels`).
- **A source added from now on starts `restricted`** (`DEFAULT`): a vault, an account, a calendar, a repository.
- **Every change of a level takes a fresh code, both ways** (`CODE_NEEDED`, audited in destination_log): up widens
  where a run that read more may write; down widens where what's read there may travel. Loam's own levels in
  loam.integrations.api (`patch_levels`); a vault's in loam.integrations.store.level_changed; an account's in loam.gateway; a calendar's and
  a repository's in loam.integrations.store.update_source. One exception, as ADR 0061 leaves the host's command line out
  of its gate: `loam integration add-vault --level` (scripts/vault-add.sh) takes no code, a shell on loam's host being
  yours already, and is audited all the same (loam.cli.vault_add).
- **Clearance** (loam.agents, migration 0129): each agent's, versioned, `NEW_AGENT` for a new one. It reads nothing
  above it: a scope or a grant that would is refused when the agent is saved or restored (loam.agents.check_clearance),
  and one a source was raised above later reads nothing (`above`: dormant). A scope reads one of loam's own
  (`SCOPE_SOURCES`); your profile goes to an agent cleared for its read level (loam.agents.reads_profile). Changing a
  clearance takes the code too, either way.
- **Ceilings** (loam.agents.cleared, migration 0132): a task may have one at or below its agent's
  clearance (`goal.ceiling`, set by you: lowering is free, raising or removing takes the code); a run started for it gets
  it (`agent_run.ceiling`), and reads up to `under(clearance, ceiling)`: everything above is hidden from it, so its level
  never rises above the ceiling. A goal marked `#private` (`goal.private`, and every subgoal) is `private` whatever your
  goals' level, hidden from every run below `private` (loam.goals.visible). So is a note tagged `#private`, whatever
  its vault's level (loam.integrations.vault.marked, hidden in loam.notes.shown, read in loam.notes.saw),
  and mail, an event or a meeting a rule marks (loam.private_rules, migration 0133; a meeting's Granola
  tag rule with `#private`, loam.meetings). Removing a rule, or narrowing one, takes the code (`RULE_CODE_NEEDED`).
"""

import sqlite3
from typing import Literal

LEVELS = ("standard", "restricted", "private")
Level = Literal["standard", "restricted", "private"]
DEFAULT: Level = "restricted"  # a source added from now on (a new user's sources start restricted)
NEW_AGENT: Level = "restricted"  # a new agent's clearance (the owner, 2026-12-01)
# The scopes that read one of loam's own sources, by its key in OWN: `assigned` reads none (your share, at standard).
SCOPE_SOURCES = {"read": "goals", "contacts": "contacts", "reading": "reading"}

# Loam's own sources, by their key here and their column on the owner's row; what each starts at (0128_levels).
OWN: dict[str, tuple[str, Level]] = {
    "goals": ("goals_level", "restricted"),
    "contacts": ("contacts_level", "private"),
    "reading": ("reading_level", "restricted"),
    "profile_read": ("profile_read_level", "restricted"),  # USER.md and memory's view of you, as something agents read
    "profile_write": ("profile_write_level", "private"),  # the same, as where a run keeps memory about you
}

CODE_NEEDED = ("A level decides where what agents read may go, so changing one needs the 6-digit code your authenticator"
               " app shows now.")
# A rule that marks items #private (mail and events, loam.private_rules; meetings, Granola's tag rules) removed, or
# changed to match less, lets agents below `private` read what it hid.
RULE_CODE_NEEDED = ("Removing a #private rule, or changing one so it matches less, lets agents read what it hid, so it needs"
                    " the 6-digit code your authenticator app shows now.")

# staff-engineer: destination_log keys a row by its integration; loam's own levels have none, so they're audited under
# id 0, which no integration ever has (AUTOINCREMENT starts at 1), named "loam". A table of its own if a second appears.
OWN_ID, OWN_NAME = 0, "loam"


def rank(level: str) -> int:
    """A level's place: 0 standard, 1 restricted, 2 private. ValueError for anything else."""
    return LEVELS.index(level)


def sensitive(level: str) -> bool:
    """Whether a source at this level is above `standard`: what puts an agent's reach above it (loam.agents.reach), and
    what keeps its messages to you (loam.gateway)."""
    return rank(level) > 0


def above(level: str, clearance: str) -> bool:
    """Whether a source at `level` is above a clearance: an agent with it reads nothing there."""
    return rank(level) > rank(clearance)


def under(clearance: str, ceiling: int | None) -> str:
    """What a run reads up to: its agent's clearance, or the run's ceiling (a rank) when that's lower. No ceiling (None)
    is the clearance: never higher, so a ceiling loam can't place never widens anything."""
    return clearance if ceiling is None or ceiling >= rank(clearance) else LEVELS[ceiling]


def of_config(config: dict) -> str:
    """A stored config's level (a vault's): `private` when it has none, failing closed. Every vault has one since 0128
    and every save writes it, so none means a row loam didn't write; whoever reads it and `level_changed`, which gates a
    change from it, agree on this, so any real change still takes the code. A new one's is `DEFAULT` (its model's)."""
    return config.get("level", "private")


def own(conn: sqlite3.Connection) -> dict[str, Level]:
    """Loam's own levels, by key (`OWN`): the owner's, or what each starts at before there's an owner."""
    row = conn.execute(f"SELECT {', '.join(c for c, _ in OWN.values())} FROM owner").fetchone()
    return {key: (row[column] if row is not None else start) for key, (column, start) in OWN.items()}
