"""The `webhook` kind (ADR 0034's): a hook, an address another app calls. Apple
Shortcuts, Home Assistant, Zapier, IFTTT, n8n or a script sends `POST /api/v1/integrations/{id}/push` with
`Authorization: Bearer loampush_…`, and the hook does its one action with it, chosen when it's added:
- `inbox`, **Add to your Inbox**: an entry in your Inbox (loam.unplanned), like any other. Hooks made earlier do this.
- `reader`, **Save to the Reader**: the page at the call's `url`, saved as Save does (loam.reader_save: the same fetch,
  one document per address).
- `task`, **Make a task**: an unassigned goal of yours from the call's `title`, on its `date` or `horizon` (today when
  it gives neither), with its `notes` and `tags`, made as your Inbox places one (goals.create: no `@name` is read).
- `agent`, **Hand to an agent**: the call, any JSON object, waits in your Inbox until you allow it (loam.hook_calls),
  then becomes a task for the agent you chose (`agent_id`), your `instruction` its title, the call attached as data from
  the hook, the run raised to the hook's `level`. Choosing it, or changing the agent, the instruction or the level, takes
  a fresh code, as `action` does; the agent must be cleared for the level (`check_config`).

It's a declared kind and nothing more: push (loam.integrations.push) takes the call with the push token, the switch, the
sync log and revocation as Kindle's, reads it by its action's payload (PAYLOADS) and stores it by what it was read as. A
hook does one thing: a token of another hook, or of Kindle, can't call this one, so a leaked token does this hook's action
and nothing else. Changing the action takes a fresh 6-digit code: `action` isn't an everyday field, so store.moves gates
it as any other.

- **The payloads**, each refusing what it doesn't name (422), each with the `shape` push stores it by: `Entry` for the
  Inbox, only `title` needed, the Inbox's own rules for the rest (unplanned.add); `Page` for the Reader, `url`; `Task`,
  `title`, and a `date` (YYYY-MM-DD, no time of day) or a `horizon`, not both. `key`, the same rules for each: for an
  entry or a task, the sender's name for it, so the same key again changes that entry or goal (a goal only while it's
  unassigned, not deleted and not repeating), never makes another. A
  page is its address: the same address again answers with its document, whatever the key, as Save does, and a call
  never changes a document.
- **Its limits** (push.py): 16 KB a call (413), 60 calls a minute per hook and per address (429), and per hook 500 open
  entries in your Inbox, 500 documents in your Reader's Inbox or 500 open goals (429 `too_many_open`), so a leaked token
  can't bury any of them.
- **Content is data:** your Inbox never wakes an agent, an `@name` in a title or notes is plain text (ADR 0030): a task
  is made unassigned and mentions no one, and a saved page is the library's, as any document is. A call to an agent's
  hook reaches it only as you allow, labelled as the hook's, unverified (ADR 0030's amendment).
"""

import re
import sqlite3
from datetime import date
from typing import Annotated, ClassVar, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, Strict, StringConstraints, model_validator

from loam import agents, goals, levels, unplanned  # a goal's notes; the Inbox's PLACES and TITLE_MAX
from loam.errors import Invalid
from loam.integrations import core
from loam.levels import DEFAULT, Level

PUSH_LIMIT = 16 * 1024  # bytes of one call's whole JSON body
KEY_MAX = 100  # characters of the sender's key: stored as "<hook id>:<key>", within the Inbox's unplanned.KEY_MAX
TAGS_MAX = 20
URL_MAX = 2000  # characters of a page's address, as Save takes it (reader_save.SaveIn)
# Control characters and those that turn text's direction (Unicode's bidi controls): never in a key, where they'd hide
# what it is.
HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _plain(key: str) -> str:
    if HIDDEN.search(key):
        raise ValueError("a key has no control or text-direction characters")
    return key


# Stripped; one that's empty then is refused (422), as one with a control or text-direction character is.
Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=KEY_MAX), AfterValidator(_plain)]


class Entry(BaseModel):
    """One entry for your Inbox, as the sender sends it: its fields' types here, the Inbox's own rules for their values
    (unplanned.add: a title on one line, an http(s) link, tags as loam spells them)."""

    model_config = ConfigDict(extra="forbid")
    shape: ClassVar[str] = "inbox_entry"
    title: str
    link: str | None = None
    tags: list[str] = Field(default=[], max_length=TAGS_MAX)
    horizon: Literal[unplanned.PLACES] | None = None
    key: Key | None = None


class Page(BaseModel):
    """One page for the Reader, as the sender sends it: its address, which Save's fetch refuses when it doesn't
    fetch it (loam.reader_save). `key` is checked as an entry's; the address is what makes a page the same one."""

    model_config = ConfigDict(extra="forbid")
    shape: ClassVar[str] = "web_page"
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=URL_MAX)]
    key: Key | None = None


# Strict: YYYY-MM-DD only; a Unix time or a time of day is refused, never read as a day. (A name of its own: in the model
# the field `date` would shadow the type.)
# At most 9998-12-31: a goal's period and its neighbours' reach a day past it (goals._siblings), which 9999-12-31 has not.
LAST_DAY = date(9998, 12, 31)


def _not_too_late(day: date) -> date:
    if day > LAST_DAY:
        raise ValueError(f"a date up to {LAST_DAY.isoformat()}")
    return day


Day = Annotated[date, Strict(), AfterValidator(_not_too_late)]


def _line(title: str) -> str:
    title = " ".join(title.split())
    if not 0 < len(title) <= unplanned.TITLE_MAX:
        raise ValueError(f"a title of 1 to {unplanned.TITLE_MAX} characters")
    return title


class Task(BaseModel):
    """One task, as the sender sends it: a title, on one line once its spaces are squeezed, and where it goes, a
    `date` (YYYY-MM-DD only, no time of day: a day goal on it) or a `horizon` (this week, month or year, today for a
    day), not both; neither is today. `notes` and `tags` as a goal's. An `@name` in any of it is text: push makes the
    goal as your Inbox places one, unassigned, with no mention."""

    model_config = ConfigDict(extra="forbid")
    shape: ClassVar[str] = "goal"
    title: Annotated[str, AfterValidator(_line)]
    date: Day | None = None
    horizon: Literal[unplanned.PLACES] | None = None
    notes: goals.Notes | None = None
    tags: list[str] | None = Field(default=None, max_length=TAGS_MAX)
    key: Key | None = None

    @model_validator(mode="after")
    def _one_place(self) -> "Task":
        if self.date is not None and self.horizon is not None:
            raise ValueError("a date or a horizon, not both")
        return self


class Call(BaseModel):
    """One call for an agent (Hand to an agent), as the sender sends it: any JSON object, since the agent reads it
    (loam.hook_calls hands it over whole, as data). Only its size (PUSH_LIMIT) and its `key`, checked as an entry's,
    are refused; it's the one payload that takes fields it doesn't name (core.OPEN_SHAPES)."""

    model_config = ConfigDict(extra="allow")
    shape: ClassVar[str] = "hook_call"
    key: Key | None = None


# Each action's payload, in the order Settings offers them, with its label in WebhookConfig's choices and its
# shape's home in push.HOMES.
PAYLOADS: dict[str, type[BaseModel]] = {"inbox": Entry, "reader": Page, "task": Task, "agent": Call}
RUNS_PER_HOUR, RUNS_PER_DAY = 10, 50  # a hook's run caps by default (decided): the calls it hands an agent


class WebhookConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Not one of the kind's everyday_config: a change takes a fresh code (store.moves), so a session alone can't make a
    # hook do something else. None stored (a hook made earlier, until migration 138) reads as the default, the Inbox.
    action: Literal["inbox", "reader", "task", "agent"] = Field(  # PAYLOADS' keys (core.check_kind)
        "inbox", title="What a call does",
        json_schema_extra={"choices": {"inbox": "Add to your Inbox", "reader": "Save to the Reader", "task": "Make a task",
                                       "agent": "Hand to an agent"}},
        description="Add to your Inbox: a call’s title becomes an entry in your Inbox. Save to the Reader: the page at a call’s url is"
                    " saved to your Reader, as Save does, once per address. Make a task: a call’s title becomes a task of yours, on its"
                    " date or horizon, assigned to no one. Hand to an agent: a call becomes a task for the agent you choose, with your"
                    " instruction, once you allow it. Changing it takes the 6-digit code.")
    # Hand to an agent: the agent, your instruction (the task's title, on one line) and the hook's level, what its
    # calls count as (ADR 0066). Each takes the code to change, as `action` does, and changing any of them ends a standing
    # allowance (Webhook.reconfigured). Settings shows them for that action only (HookAgent.svelte), not by the schema.
    agent_id: int | None = None
    instruction: Annotated[str, AfterValidator(_line)] | None = None
    level: Level = DEFAULT
    # Run caps (decided: 10 an hour, 50 a day): past one, a call on a standing allowance waits for you instead. Everyday
    # fields, changed with no code: a lower cap only asks more often, and a higher one acts only on an allowance you gave.
    runs_per_hour: int = Field(RUNS_PER_HOUR, ge=1, le=60)  # at most the calls a hook takes a minute (push.PER_MINUTE)
    runs_per_day: int = Field(RUNS_PER_DAY, ge=1, le=500)  # at most a hook's open items (push.OPEN_MAX)

    @model_validator(mode="after")
    def _handed(self) -> "WebhookConfig":
        if self.action == "agent" and (self.agent_id is None or self.instruction is None):
            raise ValueError("Hand to an agent needs the agent and your instruction")
        return self


AGENT_FIELDS = ("action", "agent_id", "instruction", "level")  # what a standing allowance was given for


def agent_problem(conn: sqlite3.Connection, agent_id: int, level: str) -> str | None:
    """Why this agent can't be handed a hook's calls at this level, in words, or None: it's gone, it isn't cleared for the
    level (ADR 0066: it would read above its clearance), or it reads no task it's given."""
    agent = conn.execute("SELECT * FROM agent WHERE id = ? AND deleted_at IS NULL", (agent_id,)).fetchone()
    if agent is None:
        return "That agent is gone: choose another"
    if levels.above(level, agent["clearance"]):
        return (f"{agent['name']} is cleared for {agent['clearance']}, below this hook’s level, {level}: choose an agent cleared"
                f" for {level}, or change the level")
    if not {"read", "assigned"} & agents.live_scopes(conn, agent):
        return f"{agent['name']} reads no task it’s given: let it read the goals you give it first"
    return None


class Webhook:
    name = "webhook"
    capabilities = frozenset({"read"})
    item_type = "inbox_entry"
    sync_mode = "delta"  # it holds no items: what it brings is your Inbox's, your Reader's or your goals'
    Config = WebhookConfig
    secret_fields = ()
    ways_in = frozenset({"push"})
    signin = "push_token"
    shapes = frozenset({"inbox_entry", "web_page", "goal", "hook_call"})  # an Entry's, a Page's, a Task's and a Call's
    payloads = PAYLOADS  # a call is read by its hook's action's (core.push_model)
    everyday_config = ("runs_per_hour", "runs_per_day")  # its run caps: no code (WebhookConfig)
    push_limit = PUSH_LIMIT
    rate_limited = True  # anything may call it: 60 calls a minute per hook and per address (push.PER_MINUTE)
    about = ("An address another app calls to add to your Inbox, save a page to your Reader, make a task or hand it to an agent:"
             " Apple Shortcuts, Home Assistant, Zapier, IFTTT, n8n or a script. Once it’s made and switched on, make a token for it."
             " What it brings reaches an agent only when it hands calls to one, and then only as you allow.")

    def discover(self, ctx: core.Ctx) -> list[core.SourceInfo]:
        return []  # no sources: what it brings is your Inbox's, your Reader's or your goals'

    def push(self, ctx: core.Ctx, payload: Entry | Page | Task | Call) -> core.Pushed:
        return core.Pushed(documents=(payload,))

    @staticmethod
    def wakes(config: dict) -> bool:
        """Whether a hook made with this config hands calls to an agent: choosing that takes a fresh code
        (secrets_api.gated_create), as changing to it does (store.moves)."""
        return config.get("action") == "agent"

    @staticmethod
    def check_config(conn: sqlite3.Connection, config: dict) -> None:
        """Inside the write that saves it (store): Hand to an agent only to an agent that may be handed its calls."""
        if config["action"] == "agent" and (why := agent_problem(conn, config["agent_id"], config["level"])):
            raise Invalid(f"config.agent_id: {why}")

    @staticmethod
    def reconfigured(conn: sqlite3.Connection, integration_id: int, before: dict, after: dict) -> None:
        """Inside the write that changes its config: a change of what it does, its agent, your instruction or its level
        puts it back on asking first (a standing allowance was given for what it was)."""
        if any(before.get(f) != after.get(f) for f in AGENT_FIELDS):
            conn.execute("DELETE FROM hook_allowance WHERE integration_id = ?", (integration_id,))
