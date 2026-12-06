"""The `github` kind (ADR 0063): one GitHub account, which loam reads over GitHub's REST API with a
fine-grained personal access token. Agents never reach GitHub (ADR 0004): loam does, here. Agents read through loam's
tools (part 3, loam.github_read), which ask `fresh` first and make only the reads `allowed` lists, and act through
loam.github_act's policy, whose one write (part 4, 4c: a comment) `allowed` lists too; nothing here hands an agent
anything.

- **One integration per account.** Its config is the account's `login`, which Test, Discover and every sync check the
  token belongs to (the token's user: a token whose resource owner is an organization is still its user's). What loam
  may read and write for agents is the token's to say: no second list of loam's. Its tag (the integration's
  default tags, one, as a vault's) and its schedule (`interval_s`, 5 minutes) are the integration's own columns, so
  neither needs a code to change (ADR 0061); the login does.
- **Repositories are its sources**, keyed by GitHub's repository id (it stays the same through a rename or a transfer)
  and named owner/name. Discover lists every one the token can see, each off until you switch it on.
- **Each one's level** (`classify`, `level`; loam.levels, ADR 0066): `standard` when GitHub says it's public, whatever
  is stored; `private` when GitHub says it's private, the account itself owns it (not an organization, not someone who
  made you a collaborator), it isn't a fork (whoever can read the repository it came from can read a fork) and you set
  it so (the source's `level`, refused anywhere else, `private_refused`, put back to `restricted` when a sync finds it
  no longer applies, and changed either way only with a fresh 6-digit code); `restricted` otherwise: a private
  repository others can read, a fork, an enterprise's internal one, one gone from the token, and one loam hasn't
  checked yet. A private repository is never `standard` (ADR 0063, the owner). Above `standard` restricts an agent that
  reads it, which part 3 enforces from a fresh answer, never a cursor alone (ADR 0063). GitHub decides public,
  who owns it and whether it's a fork; only you know whether nobody else can read your own private one, so that's
  yours to say.
- **A sync is a health check with conditional requests** (`If-None-Match`): each switched-on repository is asked for
  with its ETag, and an unchanged one answers 304, which GitHub doesn't count against the token's rate limit. What
  GitHub says of it (public, private or internal; its owner; a fork or not; archived) is its cursor (`status`). One
  GitHub no longer shows the token is a warning, and `restricted`, not a stop: the account's other repositories go on. No
  items yet: those are part 2's.
- **Every request is on a list:** every call goes through `allowed`, by method on the path httpx sends. Reads and writes
  follow the token: any GET, POST, PATCH, PUT or DELETE under a repository's id, which loam.github_read and
  loam.github_act send only for a repository the agent's grant reaches (every write held in Approvals unless you
  allowed its kind always), and the account's own three reads (`/user`, `/user/repos`, `/search/issues`, which
  loam.github_read scopes to one repository). The API is https://api.github.com, fixed: no config points the token
  anywhere else (GitHub Enterprise Server is a non-goal), `allowed` refuses a path that would change the host, and a
  redirect is never followed.
- **The token** must be fine-grained (`github_pat_…`): a classic one reaches every repository of the account with
  every scope it was given. A 401 or 403 needs your attention; a rate limit, primary or secondary, waits as GitHub says.

Errors name the host only, never the token.
"""

import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from loam.integrations import core
from loam.integrations.core import AuthError, ConfigError, Ctx, IntegrationError, PullResult, RetryableError, SourceInfo, SourceState, Window
from loam.secrets import SecretError, scrub

API = "https://api.github.com"  # fixed: the token goes to GitHub's API and nowhere else
HOST = "api.github.com"
VERSION = "2022-11-28"  # GitHub's REST API version this was written against (X-GitHub-Api-Version)
PER_PAGE, MAX_PAGES = 100, 10  # Discover lists at most 1,000 repositories
EXPIRING = timedelta(days=7)  # a token that expires sooner makes a sync a warning
# A GitHub account's name: letters, digits and single hyphens, not at either end, at most 39 (always fullmatch).
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
_REPO, _N = r"/repositories/[0-9]{1,20}", r"[0-9]{1,10}"
# A label's name as loam puts it in a path: every byte percent-encoded but the unreserved ones (quote, safe=""), so 50
# characters of up to 4 bytes are at most 200 bytes, 600 characters (ADR 0063). Only what quote makes: an unreserved
# character or an escape in capitals, never an escaped dot (`%2E%2E` is `..` to a server that decodes before it
# normalizes). A name of only dots never gets here (loam.github_act refuses it, and `allowed` a dot segment).
_LABEL = r"(?:[A-Za-z0-9._~-]|%(?!2E)[0-9A-F]{2}){1,200}"
# One segment of a path under a repository, as loam sends it (`quote(segment, safe="")`, loam.github_read): unreserved
# characters and escapes in capitals, never `.` or `..` alone, and never an escaped dot, slash or backslash, which a
# server that decodes before it normalizes could read as a step out of the repository.
_SEGMENT = r"/(?!\.{1,2}(?:/|$))(?:[A-Za-z0-9._~-]|%(?!2E|2F|5C)[0-9A-F]{2})+"
# Every GET loam makes, always fullmatch (reads follow the token): the account and its repositories (part 1), the
# search, which loam scopes to one repository and checks each hit of (part 3), and any GET under a repository's id: the
# token decides what it may read there, and loam.github_read sends one only for a repository the agent's grant reaches.
# A label's name keeps its own rule (4d: loam.github_act asks for one before it adds it): it may hold a `/`, escaped.
READS = tuple(re.compile(p) for p in (r"/user", r"/user/repos", r"/search/issues", rf"{_REPO}(?:{_SEGMENT})*", rf"{_REPO}/labels/{_LABEL}"))
# Every write loam makes, always fullmatch (writes follow the token): any under a repository's id, as a read is,
# which loam.github_act sends only for a repository the agent's `act` grant reaches, held in Approvals unless you
# allowed its kind always. A label's name keeps its own rule (4d: removing one, `a%2Fb` for `a/b`).
_UNDER = (re.compile(rf"{_REPO}(?:{_SEGMENT})*"),)
WRITES = {"POST": _UNDER, "PATCH": _UNDER, "PUT": _UNDER, "DELETE": _UNDER + (re.compile(rf"{_REPO}/issues/{_N}/labels/{_LABEL}"),)}
ALLOWED = {"GET": READS} | WRITES
SECONDARY_WAIT = 60.0  # seconds after a secondary rate limit that says no time (GitHub: wait at least a minute)
# GitHub's names for the permissions a fine-grained token has (X-Accepted-GitHub-Permissions), as its settings page says them.
PERMISSIONS = {"issues": "Issues", "pull_requests": "Pull requests", "contents": "Contents", "metadata": "Metadata", "actions": "Actions",
               "statuses": "Commit statuses", "administration": "Administration", "repository_hooks": "Webhooks",
               "deployments": "Deployments", "environments": "Environments", "pages": "Pages", "workflows": "Workflows",
               "discussions": "Discussions", "security_events": "Code scanning alerts", "vulnerability_alerts": "Dependabot alerts",
               "secret_scanning_alerts": "Secret scanning alerts"}
ACCESS = {"read": "Read-only", "write": "Read and write", "admin": "Admin"}
# The read-only permission each of loam's issue, pull request and CI tools needs on the token (part 3), for the words of
# a refusal. The token alone decides what loam reads.
READS_SAID = {"issues": "Issues", "pull_requests": "Pull requests", "actions": "Actions (CI)", "statuses": "Commit statuses (CI)"}


class GitHubConfig(BaseModel):
    """Which account it is. The token's account must be this one, so a token stored under the wrong name never reads
    another account's repositories as this one's."""

    model_config = ConfigDict(extra="forbid")

    login: str = Field(title="GitHub account", examples=["octo-owner"], json_schema_extra={"input": "text"},
                       description="Its name on GitHub, as in github.com/<name>. loam checks that the token is this account’s. Agents"
                                   " you grant read whatever the token may read in those repositories, and every write it may make"
                                   " waits for you in Approvals: give the token what agents should do, Metadata at least, and nothing more.")

    @field_validator("login")
    @classmethod
    def _login(cls, value: str) -> str:
        value = value.strip().removeprefix("@")
        if not LOGIN.fullmatch(value):
            raise ValueError("a GitHub account's name: letters, digits and single hyphens, at most 39")
        return value


# --- every request on a list: the reads and the writes ------------------------------------------------------------


class Unlisted(RuntimeError):
    """A call outside the allowlist reached the guard: a bug in loam, never sent. Not an IntegrationError, so the engine
    logs it loudly with its traceback."""


def allowed(method: str, path: str) -> None:
    """Raise Unlisted unless `method` `path` is one of the requests loam makes: the one place that decides which. Checked
    on the path httpx sends, byte for byte, to GitHub's API host: a dot segment, an escape or anything else it would
    normalize is refused, so what was checked is what goes, and where."""
    url = httpx.URL(API + path)
    if not any(p.fullmatch(path) for p in ALLOWED.get(method, ())) or url.host != HOST or url.raw_path != path.encode():
        raise Unlisted(f"GitHub {method} {path} isn't a request loam makes: refused")


def needs(res: httpx.Response, default: str) -> str:
    """What a write GitHub refused with a 403 needs, in words, from its X-Accepted-GitHub-Permissions (a `;` between sets,
    any one of which is enough; a `,` within one): "Pull requests: Read and write, or Issues: Read and write". `default`
    without the header: the action's permission as GitHub documents it."""
    sets = []
    for group in (res.headers.get("x-accepted-github-permissions") or "").split(";"):
        said = [p.strip().partition("=") for p in group.split(",") if "=" in p]
        if said:
            sets.append(" and ".join(f"{PERMISSIONS.get(k, k.replace('_', ' ').capitalize())}: {ACCESS.get(v, v)}" for k, _, v in said))
    said = ", or ".join(sets)
    return (said[:199] + "…" if len(said) > 200 else said) or default  # GitHub's header, but never a page of it


def _expiry(value: str | None) -> datetime | None:
    """GitHub-Authentication-Token-Expiration ("2026-12-01 00:00:00 UTC"), or None when absent or unreadable."""
    try:
        return datetime.strptime(value.replace("UTC", "+0000"), "%Y-%m-%d %H:%M:%S %z") if value else None
    except ValueError:
        return None


def _visibility(repo: dict) -> str:
    """What GitHub says of who can read a repository: public only when it says so plainly, internal (an enterprise's),
    else private."""
    said = repo.get("visibility")
    if repo.get("private") is False and said in (None, "public"):
        return "public"
    return "internal" if said == "internal" else "private"


def _repo(value) -> dict | None:
    """A repository as GitHub lists it, when it's one loam can read: an id and an owner/name."""
    if not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] <= 0:
        return None
    name = value.get("full_name")
    return value if isinstance(name, str) and 0 < len(name) <= 200 and "/" in name else None


class Api:
    """GitHub's REST API through the contract's HttpClient and the guard, with the account's token."""

    def __init__(self, ctx: Ctx):
        token = ctx.secrets.get("token")
        if not token.startswith("github_pat_"):
            raise ConfigError("the token isn't a fine-grained personal access token (it starts with github_pat_): make one at"
                              " github.com/settings/personal-access-tokens/new, then store it with scripts/github-token.sh")
        self.ctx, self._bearer = ctx, f"Bearer {token}"
        self.expires: datetime | None = None  # when the token expires, as GitHub said with its last answer

    def get(self, path: str, params: dict | list[tuple[str, str]] | None = None, etag: str | None = None,
            accept: str = "application/vnd.github+json", limit: int = core.MAX_BODY) -> httpx.Response:
        """A GET `allowed` lists; `limit`, a body size below the contract's (core.HttpClient.request)."""
        allowed("GET", path)
        headers = {"Authorization": self._bearer, "Accept": accept, "X-GitHub-Api-Version": VERSION}
        if etag:
            headers["If-None-Match"] = etag
        res = self.ctx.http.request("GET", f"{API}{path}" + (f"?{urlencode(params)}" if params else ""), headers=headers,
                                    own=(401, 403, 429), redirects=False, limit=limit)
        self.expires = _expiry(res.headers.get("github-authentication-token-expiration")) or self.expires
        if res.status_code == 401:
            raise AuthError(f"{HOST}: GitHub refused the token (HTTP 401): it was revoked or has expired, or it isn't the whole token")
        if res.status_code in (403, 429):
            wait = core.retry_after(res.headers.get("retry-after"))
            if wait is None and res.headers.get("x-ratelimit-remaining") == "0":
                wait = _until(res.headers.get("x-ratelimit-reset"), self.ctx.now)
            if wait is None and _says_rate_limit(res):  # a secondary rate limit: no header says how long
                wait = SECONDARY_WAIT
            if wait is not None or res.status_code == 429:
                wait = core.wait_s(wait)
                raise RetryableError(f"{HOST}: GitHub's rate limit for this token is used up (HTTP {res.status_code})"
                                     + (f"; loam tries again in {wait:.0f} s" if wait else ""), wait)
            want = needs(res, "")  # what GitHub says the read needs, in its settings' words
            raise AuthError(f"{HOST}: GitHub refused (HTTP 403): the token may not read this" + (
                f": it needs {want}. Add it to the token on github.com if agents should read this" if want else
                ". Check the repositories it has, its Metadata: Read-only permission, and that its organization approved it"))
        return res

    def write(self, method: str, path: str, body: dict | None) -> httpx.Response:
        """A write `allowed` lists, with its JSON body (None: none, as a DELETE), never redirected. GitHub's answer comes
        back as it is, 401, 403 and 429 included, for loam.github_act to tell a refusal from an outcome it can't know; a
        contract error only when no answer came (a timeout, a broken connection, a 5xx: RetryableError) or it pointed
        elsewhere (ConfigError)."""
        allowed(method, path)
        headers = {"Authorization": self._bearer, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": VERSION}
        if body is not None:
            headers["Content-Type"] = "application/json"
        res = self.ctx.http.request(method, f"{API}{path}", headers=headers, content=None if body is None else json.dumps(body),
                                    own=(401, 403, 429), redirects=False)
        self.expires = _expiry(res.headers.get("github-authentication-token-expiration")) or self.expires
        return res

    def json(self, path: str, params: dict | None = None):
        res = self.get(path, params)
        if res.status_code != 200:
            raise RetryableError(f"{HOST}: HTTP {res.status_code}")
        try:
            return res.json()
        except ValueError:
            raise RetryableError(f"{HOST}: an answer loam can't read") from None

    def login(self) -> str:
        """The account the token is, as GitHub spells it, once it's the configured one. ConfigError when it isn't."""
        me = self.json("/user")
        who = me.get("login") if isinstance(me, dict) else None
        if not isinstance(who, str) or not LOGIN.fullmatch(who):
            raise RetryableError(f"{HOST}: an answer loam can't read")
        want = self.ctx.config.login
        if who.casefold() != want.casefold():
            raise ConfigError(f"the token is {who}'s, not {want}'s: store {want}'s token under this secret's name, or add {who} as an"
                              " account of its own")
        return who

    def repos(self) -> list[dict]:
        """Every repository the token can see, each once, at most MAX_PAGES pages of them."""
        found: dict[int, dict] = {}
        for page in range(1, MAX_PAGES + 1):
            batch = self.json("/user/repos", {"per_page": PER_PAGE, "page": page, "sort": "full_name"})
            if not isinstance(batch, list):
                raise RetryableError(f"{HOST}: an answer loam can't read")
            found |= {r["id"]: r for r in map(_repo, batch) if r is not None}
            if len(batch) < PER_PAGE:
                return list(found.values())
        self.ctx.warn(f"the token sees more than {MAX_PAGES * PER_PAGE} repositories; loam lists the first {MAX_PAGES * PER_PAGE}")
        return list(found.values())


def rate_limited(res: httpx.Response) -> bool:
    """A 429, or a 403 that's GitHub's rate limit (primary or secondary), not a refusal."""
    return res.status_code == 429 or res.status_code == 403 and (res.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in res.headers
                                                                 or _says_rate_limit(res))


def _says_rate_limit(res: httpx.Response) -> bool:
    try:
        said = res.json().get("message")
    except (ValueError, AttributeError):
        return False
    return isinstance(said, str) and "rate limit" in said.casefold()


def _until(reset: str | None, now: datetime) -> float | None:
    """X-RateLimit-Reset, epoch seconds, as the seconds from now until then."""
    try:
        return max(float(reset) - now.timestamp(), 0.0) if reset else None
    except ValueError:
        return None


# --- who can read a repository: what part 3's restricted rule reads ------------------------------------------------------


def classify(status: dict, level: str) -> str:
    """A repository's level (loam.levels), from what GitHub said of it (`GitHub.status`) and the level you set (the
    source's `level`): `standard` only when GitHub says it's public; `private` only when it says private, the account
    owns it, it isn't a fork and you set it so; `restricted` otherwise, a fork set to private included."""
    if status.get("visibility") == "public":
        return "standard"
    mine = status.get("visibility") == "private" and status.get("mine") is True and status.get("fork") is False
    return "private" if mine and level == "private" else "restricted"


def level(source) -> str:
    """`classify` for an `integration_source` row of a github integration, as its last sync left it. Part 3's read tools
    don't rest on this alone: each asks GitHub first, conditionally (ADR 0063), and classifies that answer."""
    return classify(GitHub.status(source["cursor"]), source["level"])


def said(repo: dict, login: str) -> dict:
    """A repository's cursor, from GitHub's answer for it: who can read it, who owns it, whether the account does, whether
    it's a fork or archived, and its owner/name now (what part 3's search names it by)."""
    owner = repo.get("owner") if isinstance(repo.get("owner"), dict) else {}
    who = owner.get("login") if isinstance(owner.get("login"), str) and LOGIN.fullmatch(owner["login"]) else ""
    mine = owner.get("type") == "User" and who.casefold() == login.casefold()
    return {"visibility": _visibility(repo), "owner": who, "mine": mine, "fork": repo.get("fork") is not False,  # not said: a fork
            "archived": repo.get("archived") is True, "name": repo["full_name"]}


def fresh(api: Api, source, login: str) -> tuple[dict, str] | None:
    """What GitHub says of a repository now, which part 3's reads ask before reading anything (ADR 0063): (its `status`,
    its owner/name), or None when GitHub doesn't show it to the token any more. Asked with the source's ETag: a 304 costs
    no rate limit and means its last sync's cursor still holds; a cursor from before it kept the name or the fork is asked
    for again, whole. Never stored: the next sync records what changed."""
    path = f"/repositories/{source['remote_id']}"
    res = api.get(path, etag=source["http_validator"])
    if res.status_code == 304:
        try:
            name = json.loads(source["cursor"] or "{}").get("name")
        except (ValueError, AttributeError):
            name = None
        if isinstance(name, str) and GitHub.status(source["cursor"]).get("visibility"):
            return GitHub.status(source["cursor"]), name
        res = api.get(path)
    if res.status_code == 404:
        return None
    if res.status_code != 200:
        raise RetryableError(f"{HOST}: HTTP {res.status_code}")
    try:
        repo = _repo(res.json())
    except ValueError:
        repo = None
    if repo is None:
        raise RetryableError(f"{HOST}: an answer loam can't read")
    return GitHub.status(json.dumps(said(repo, login))), repo["full_name"]


# --- the kind ---------------------------------------------------------------------------------------------------------


class GitHub:
    name = "github"
    capabilities = frozenset({"read"})  # acting on GitHub is loam.github_act's, through the gateway's policy, never write()
    item_type = "issue"  # none yet: part 2 brings issues and pull requests (GitHub's API calls both issues)
    sync_mode = "snapshot"  # its sources hold no items: a pull stores none, and deletes none
    Config = GitHubConfig
    secret_fields = ("token",)
    interval_s = 300
    about = ("A GitHub account, read by loam with a fine-grained token: its repositories, each off until you switch it on, and for"
             " each who can read it. Agents never reach GitHub themselves: an agent you grant reads what the token may read there."
             " scripts/github-token.sh stores the token.")

    def __init__(self):
        self._api: Api | IntegrationError | None = None  # a run's, its login checked once (the engine makes one instance per run)
        self._warned = False

    def _checked(self, ctx: Ctx) -> Api:
        """The run's Api, once the token is the account's; a token that isn't fails every repository of the run alike,
        asked once."""
        if self._api is None:
            try:
                api = Api(ctx)
                api.login()
                self._api = api
            except (AuthError, ConfigError) as exc:  # never retried within a run; a transient error is, by the next repository
                self._api = exc
        if isinstance(self._api, IntegrationError):
            raise self._api
        return self._api

    @staticmethod
    def status(cursor: str | None) -> dict:
        """What the page shows of a repository, as GitHub said at the last sync: who can read it, who owns it, whether the
        account does (`mine`), whether it's a fork, and whether it's archived; `{"gone": True}` once GitHub no longer showed
        it to the token. A cursor from before loam kept the fork is not checked yet (`{}`), so shared, until the next sync,
        which asks for it whole."""
        try:
            found = json.loads(cursor) if cursor else {}
        except ValueError:
            return {}
        if isinstance(found, dict) and found.get("gone") is True:
            return {"gone": True}
        if not isinstance(found, dict) or found.get("visibility") not in ("public", "private", "internal") \
                or not isinstance(found.get("fork"), bool):
            return {}
        return {"visibility": found["visibility"], "owner": str(found.get("owner") or ""), "mine": found.get("mine") is True,
                "fork": found["fork"], "archived": found.get("archived") is True}

    level_of = staticmethod(level)  # a source's level, as store.source_json shows it (ADR 0066)

    @staticmethod
    def level_refused(cursor: str | None, level: str) -> str | None:
        """Why a repository's level can't be set to `level` now (store.update_source refuses it), or None. `standard`
        never: GitHub decides public, and a private repository is never standard (ADR 0063). `private` only on a private
        one the account itself owns and that isn't a fork, as GitHub last said (a sync that finds that no longer so puts
        it back to `restricted`: `private_refused`). `restricted` always."""
        if level == "standard":
            return "A repository is standard only when it's public on GitHub, and then always: a private one is restricted or private"
        return GitHub.private_refused(cursor) if level == "private" else None

    @staticmethod
    def private_refused(cursor: str | None) -> str | None:
        """Why a repository can't be `private` now, or None: only a private one the account itself owns and that isn't a
        fork, as GitHub last said."""
        said = GitHub.status(cursor)
        if said.get("visibility") == "private" and said.get("fork"):
            return "Private is never for a fork: whoever can read the repository it came from can read it"
        if said.get("visibility") == "private" and said.get("mine"):
            return None
        if said.get("visibility") == "private":
            return f"Private is for a private repository your account owns, and this one is {said.get('owner') or 'someone else'}'s on GitHub"
        if said.get("visibility") in ("public", "internal"):
            return f"Private is for a private repository your account owns, and this one is {said['visibility']} on GitHub"
        return "loam hasn't checked this repository on GitHub yet: switch it on, and once it has synced, try again"

    def discover(self, ctx: Ctx) -> list[SourceInfo]:
        """Every repository the token can see, once the token is the account's; each off until you switch it on."""
        api = self._checked(ctx)
        return sorted((SourceInfo(str(r["id"]), r["full_name"], visible=False) for r in api.repos()), key=lambda s: s.name.casefold())

    def check(self, ctx: Ctx) -> list[tuple[bool, str]]:
        """For Test: whose token it is, how many repositories it sees, and when it expires. Never a repository's name."""
        try:
            api = Api(ctx)
            who = api.login()
            count = len(api.repos())
        except (IntegrationError, SecretError) as exc:
            return [(False, scrub(str(exc)))]
        found = [(True, f"The token is {who}'s; it sees {count} repositor{'y' if count == 1 else 'ies'}")]
        if api.expires is None:
            return found + [(True, "It doesn't expire")]
        soon = api.expires - ctx.now < EXPIRING
        return found + [(not soon, f"It expires on {api.expires.date().isoformat()}" + (": make a new one before then" if soon else ""))]

    def pull(self, ctx: Ctx, source: SourceState, window: Window) -> PullResult:
        """One repository, asked for with its ETag: unchanged, a 304 that costs no rate limit; changed, what GitHub says
        of who can read it and who owns it. Gone, or out of the token's reach: a warning, `shared`, and the others go on."""
        api = self._checked(ctx)
        checked = GitHub.status(source.cursor) != {}  # a cursor from before loam kept the fork: asked for whole
        res = api.get(f"/repositories/{source.remote_id}", etag=source.http_validator if checked else None)
        if api.expires is not None and api.expires - ctx.now < EXPIRING and not self._warned:
            self._warned = True
            ctx.warn(f"the token expires on {api.expires.date().isoformat()}: make a new one and store it with"
                     f" scripts/github-token.sh --yes {ctx.config.login}")
        if res.status_code == 304:
            return PullResult(not_modified=True)
        if res.status_code == 404:  # one repository gone mustn't stop the account's others
            ctx.warn(f"GitHub doesn't show repository {source.remote_id} to the token any more: it was deleted, or the token no"
                     " longer has it. Give the token the repository again, or switch it off here")
            return PullResult(cursor=json.dumps({"gone": True}), http_validator="")
        if res.status_code != 200:
            raise RetryableError(f"{HOST}: HTTP {res.status_code}")
        try:
            repo = _repo(res.json())
        except ValueError:
            repo = None
        if repo is None:
            raise RetryableError(f"{HOST}: an answer loam can't read")
        return PullResult(cursor=json.dumps(said(repo, ctx.config.login)), http_validator=res.headers.get("etag") or "")  # none: the old one goes
