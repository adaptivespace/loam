"""A fake GitHub REST API for the `github` kind's tests: httpx.MockTransport, neutral accounts and repositories.
(tests/fake_github.py is another: github.com's releases, for the install scripts.)

It answers what the kind asks: `GET /user`, `GET /user/repos` (paged) and `GET /repositories/{id}`, each with an ETag,
and a 304 to `If-None-Match` with the current one; and what agents read (part 3), under `/repositories/{id}/…` of a
repository the token sees: an issue, a pull request (and its diff, as `Accept: application/vnd.github.diff`), their
comments, a pull request's files, reviews and line comments, a commit's statuses and Actions runs, each list paged
(`per_page`, `page`), and `/search/issues`, whose `repo:` qualifiers it honours, plus `stray` hits of other repositories
it adds to every answer (a search that went wider than asked). `add_pull` and `add_issue` put them there. It records every
request, so a test can say none was anything but a GET to api.github.com. Switches: `status` (every answer that status),
`limited` (a used-up rate limit), `secondary` (a secondary rate limit: a 403 that says so in its message only), `etags`
(off: answers carry none), `expires`, `too_large` (pull requests whose diff GitHub refuses, 406). A diff has an ETag
too, and `diff_bodies` counts the diffs it sent whole.

Writes: `POST /repositories/{id}/issues/{n}/comments` on an issue or a pull request it has adds the comment
to its conversation and answers 201 with its `html_url`; `POST /repositories/{id}/issues` opens an issue (201, its number
and `html_url`); `POST …/issues/{n}/labels` adds labels and `DELETE …/issues/{n}/labels/{name}` removes one (200, the
issue's labels; 404 when it hasn't got it). Labels (4d): each repository's are `labels` (`bug` and `docs`), and
`GET /repositories/{id}/labels/{name}` finds one as GitHub does, its case aside, answering GitHub's name. As GitHub does
(the check by hand), adding a label the repository hasn't got makes it: `made` records each, so a test can say loam
never let that happen. A label's name is read from the path as sent (`raw_path`), one segment percent-decoded, so a `/`
loam didn't encode is another path, a 404. For writes only: `permissions` (a 403 with that X-Accepted-GitHub-Permissions
header, the token lacking it), `locked` (issues whose conversation is locked: a 403 that says so), `write_fails`
("timeout", "secondary" or a 5xx status: an outcome the caller can't know), `elsewhere` (an html_url outside the
repository).

Reviews (4e): `POST /repositories/{id}/pulls/{n}/reviews` on a pull request it has adds the review to its `reviews`
(200, its id, state and `html_url`) and keeps what was sent whole in `submitted`. As GitHub does (the check by
hand), it takes a review of any commit, the head or not: what loam checks first is what keeps a review to the head.
`files(rid, n, {path: patch})` sets a pull request's files, each with its patch (None: GitHub shows none), and `push`
moves its head; a test moves its base by `pulls[key]["base"]["ref"]`.

Anything else an agent reads (github_api_get): `extra[(repository id, path under it)]`, a function of the request
that answers it, the path as httpx decodes it (`/contents/a b.md`); one the repository hasn't got is a 404.
"""

import hashlib
import json
import re
from collections.abc import Callable
from urllib.parse import unquote

import httpx

OWNER_TOKEN = "github_pat_11OCTOOWNER0123456789_" + "o" * 59
OTHER_TOKEN = "github_pat_11EXAMPLEORG0123456789_" + "e" * 59
CLASSIC_TOKEN = "ghp_" + "c" * 36


def repo(rid: int, full_name: str, visibility: str = "private", archived: bool = False, fork: bool = False) -> dict:
    return {"id": rid, "full_name": full_name, "name": full_name.split("/")[1], "private": visibility != "public",
            "visibility": visibility, "archived": archived, "fork": fork,
            "owner": {"login": full_name.split("/")[0], "type": "Organization" if full_name.startswith("example-org/") else "User"}}


class FakeGitHub:
    def __init__(self):
        self.tokens = {OWNER_TOKEN: "octo-owner", OTHER_TOKEN: "octo-other"}  # token → whose it is
        self.repos = {"octo-owner": [repo(101, "octo-owner/notes"), repo(102, "octo-owner/site", "public"),
                                     repo(103, "example-org/platform", "internal"),
                                     repo(104, "example-org/infra"),  # private, an organization's
                                     repo(105, "octo-friend/garden")],  # private, another user's: octo-owner collaborates
                      "octo-other": [repo(201, "example-org/handbook")]}
        self.status = 200
        self.limited: int | None = None  # epoch seconds the rate limit resets at: every answer a 403 until then
        self.secondary = False
        self.etags = True
        self.expires = "2027-06-30 00:00:00 UTC"
        self.requests: list[httpx.Request] = []
        self.items: dict[tuple[int, int], dict] = {}  # (repository id, number) → an issue or a pull request, as /issues/{n} answers
        self.pulls: dict[tuple[int, int], dict] = {}  # → as /pulls/{n} answers
        self.diffs: dict[tuple[int, int], str] = {}
        self.lists: dict[tuple[int, int, str], list] = {}  # (id, number, comments | files | reviews | review_comments) → items
        self.statuses: dict[str, list] = {}  # head sha → commit statuses
        self.runs: dict[str, list] = {}  # head sha → Actions runs
        self.stray: list[dict] = []  # search hits of other repositories, added to every search
        self.too_large: set[tuple[int, int]] = set()
        self.diff_bodies = 0  # diffs sent whole (a 304 sends none)
        self.permissions: str | None = None  # writes: a 403 with this X-Accepted-GitHub-Permissions, e.g. "pull_requests=write; issues=write"
        self.locked: set[tuple[int, int]] = set()  # (repository id, number) whose conversation is locked
        self.write_fails: str | int | None = None  # writes: "timeout", "secondary" or a 5xx status
        self.elsewhere: bool | str = False  # writes: an html_url outside the repository (True), or under this address
        self.labels: dict[int, list[str]] = {r["id"]: ["bug", "docs"] for rs in self.repos.values() for r in rs}  # a repository's
        self.made: list[tuple[int, str]] = []  # (repository id, name): labels GitHub made because one it hadn't got was added
        self.submitted: list[dict] = []  # reviews, each as sent
        # any other read (rid, rest) or write (rid, "PUT /contents/a.md"), its answer; a read's comes first
        self.extra: dict[tuple[int, str], Callable[[httpx.Request], httpx.Response]] = {}
        self.transport = httpx.MockTransport(self._handle)

    def add_issue(self, rid: int, number: int, title: str = "A made-up issue", body: str = "What happened.", **more) -> dict:
        found = self.find(rid)
        item = {"number": number, "title": title, "body": body, "state": "open", "user": {"login": "octo-friend"}, "labels": [{"name": "bug"}],
                "comments": 0, "created_at": "2026-11-20T09:00:00Z", "updated_at": "2026-11-21T09:00:00Z", "closed_at": None,
                "html_url": f"https://github.com/{found['full_name']}/issues/{number}",
                "repository_url": f"https://api.github.com/repos/{found['full_name']}"} | more
        self.items[(rid, number)] = item
        return item

    def add_pull(self, rid: int, number: int, title: str = "A made-up change", body: str = "Why it changes.", diff: str = "", sha: str = "a" * 40) -> dict:
        item = self.add_issue(rid, number, title, body, pull_request={"url": "x"}, html_url=f"https://github.com/{self.find(rid)['full_name']}/pull/{number}")
        self.pulls[(rid, number)] = {k: v for k, v in item.items() if k != "pull_request"} | {
            "draft": False, "merged": False, "merged_at": None, "commits": 1, "changed_files": 1, "additions": 1, "deletions": 0, "review_comments": 0,
            "base": {"ref": "main", "sha": "b" * 40, "label": "octo-owner:main"}, "head": {"ref": "change", "sha": sha, "label": "octo-friend:change"},
            "requested_reviewers": [{"login": "octo-owner"}]}
        self.diffs[(rid, number)] = diff or "diff --git a/notes.md b/notes.md\n--- a/notes.md\n+++ b/notes.md\n@@ -1 +1 @@\n-old\n+new\n"
        return item

    def files(self, rid: int, number: int, patches: dict[str, str | None]) -> None:
        self.lists[(rid, number, "files")] = [{"filename": path, "status": "modified", "additions": 1, "deletions": 1}
                                              | ({"patch": patch} if patch is not None else {}) for path, patch in patches.items()]

    def push(self, rid: int, number: int, sha: str) -> None:
        self.pulls[(rid, number)]["head"]["sha"] = sha

    def _answer(self, request: httpx.Request, body, status: int = 200) -> httpx.Response:
        text = json.dumps(body, ensure_ascii=False)  # as GitHub sends it: UTF-8, not \u escapes
        etag = f'W/"{hashlib.sha256(text.encode()).hexdigest()[:16]}"'
        headers = ({"ETag": etag} if self.etags else {}) | ({"GitHub-Authentication-Token-Expiration": self.expires} if self.expires else {})
        if self.etags and request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers=headers)
        return httpx.Response(status, text=text, headers=headers | {"Content-Type": "application/json"})

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        who = self.tokens.get(token)
        if who is None:
            return httpx.Response(401, json={"message": "Bad credentials"})
        if self.limited is not None:
            return httpx.Response(403, json={"message": "API rate limit exceeded"},
                                  headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(self.limited)})
        if self.secondary:
            return httpx.Response(403, json={"message": "You have exceeded a secondary rate limit. Please wait a few minutes before you try again."})
        if self.status != 200:  # a 3xx says go elsewhere, which the kind never does
            return httpx.Response(self.status, json={"message": "nope"}, headers={"Location": "https://elsewhere.example/x"})
        path = request.url.path
        if path == "/user":
            return self._answer(request, {"login": who, "id": 7})
        if path == "/user/repos":
            per_page, page = int(request.url.params["per_page"]), int(request.url.params["page"])
            mine = sorted(self.repos[who], key=lambda r: r["full_name"])
            return self._answer(request, mine[(page - 1) * per_page:page * per_page])
        if path == "/search/issues":
            return self._search(request, who)
        under = re.fullmatch(r"/repositories/([0-9]+)(/.*)?", path)
        if under:
            found = next((r for r in self.repos[who] if r["id"] == int(under[1])), None)
            if found is None:
                return httpx.Response(404, json={"message": "Not Found"})
            if request.method in ("POST", "PATCH", "PUT", "DELETE"):
                return self._write(request, found, under[2] or "")
            return self._answer(request, found) if not under[2] else self._read(request, found["id"], under[2])
        return httpx.Response(404, json={"message": "Not Found"})

    def _write(self, request: httpx.Request, found: dict, rest: str) -> httpx.Response:
        if self.write_fails == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if self.write_fails == "secondary":
            return httpx.Response(403, json={"message": "You have exceeded a secondary rate limit and have been temporarily blocked from content creation."})
        if isinstance(self.write_fails, int):  # a 3xx says go elsewhere, which loam never follows
            return httpx.Response(self.write_fails, json={"message": "Server Error"},
                                  headers={"Location": "https://elsewhere.example/x"} if 300 <= self.write_fails < 400 else {})
        if self.permissions:
            return httpx.Response(403, json={"message": "Resource not accessible by personal access token"},
                                  headers={"X-Accepted-GitHub-Permissions": self.permissions})
        if (found["id"], f"{request.method} {rest}") in self.extra:
            return self.extra[(found["id"], f"{request.method} {rest}")](request)
        if request.method == "POST" and rest == "/issues":
            return self._open(request, found)
        if request.method == "POST" and (m := re.fullmatch(r"/pulls/([0-9]+)/reviews", rest)):
            return self._review(request, found, int(m[1]))
        raw = re.fullmatch(r"/repositories/[0-9]+/issues/([0-9]+)/labels(?:/([^/]+))?", request.url.raw_path.decode())
        if raw and (raw[2] is None) == (request.method == "POST"):
            key = (found["id"], int(raw[1]))
            if key not in self.items:
                return httpx.Response(404, json={"message": "Not Found"})
            return self._label(request, found["id"], key, unquote(raw[2]) if raw[2] else None)
        m = re.fullmatch(r"/issues/([0-9]+)/comments", rest) if request.method == "POST" else None
        key = (found["id"], int(m[1])) if m else None
        if key not in self.items:
            return httpx.Response(404, json={"message": "Not Found"})
        if key in self.locked:
            return httpx.Response(403, json={"message": "Unable to create comment because issue is locked."})
        comments = self.lists.setdefault((*key, "comments"), [])
        cid = 5000 + sum(len(v) for k, v in self.lists.items() if k[2] == "comments")
        where = self.elsewhere if isinstance(self.elsewhere, str) else "https://elsewhere.example" if self.elsewhere else f"https://github.com/{found['full_name']}"
        made = {"id": cid, "user": {"login": "octo-owner"}, "body": json.loads(request.content)["body"],
                "html_url": f"{where}/issues/{key[1]}#issuecomment-{cid}"}
        comments.append(made)
        return httpx.Response(201, json=made)

    def _review(self, request: httpx.Request, found: dict, number: int) -> httpx.Response:
        if (found["id"], number) not in self.pulls:
            return httpx.Response(404, json={"message": "Not Found"})
        sent = json.loads(request.content)
        self.submitted.append(sent)
        reviews = self.lists.setdefault((found["id"], number, "reviews"), [])
        rid = 7000 + len(self.submitted)
        state = {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}[sent["event"]]
        made = {"id": rid, "user": {"login": "octo-owner"}, "body": sent.get("body", ""), "state": state, "commit_id": sent["commit_id"],
                "submitted_at": "2026-11-29T10:00:00Z", "html_url": f"https://github.com/{found['full_name']}/pull/{number}#pullrequestreview-{rid}"}
        reviews.append(made)
        return httpx.Response(200, json=made)

    def _open(self, request: httpx.Request, found: dict) -> httpx.Response:
        sent = json.loads(request.content)
        number = 1 + max((n for rid, n in self.items if rid == found["id"]), default=0)
        item = self.add_issue(found["id"], number, sent["title"], sent.get("body"), labels=[], user={"login": "octo-owner"})
        return httpx.Response(201, json=item)

    def _find_label(self, rid: int, name: str) -> str | None:
        """The repository's label of that name, as GitHub finds one: its case aside."""
        return next((n for n in self.labels[rid] if n.casefold() == name.casefold()), None)

    def _label(self, request: httpx.Request, rid: int, key: tuple[int, int], name: str | None) -> httpx.Response:
        on = self.items[key]["labels"]
        if name is None:  # adding: GitHub makes each one the repository hasn't got (the check by hand)
            for wanted in json.loads(request.content)["labels"]:
                if (have := self._find_label(rid, wanted)) is None:
                    self.labels[rid].append(have := wanted)
                    self.made.append((rid, wanted))
                if have not in [label["name"] for label in on]:
                    on.append({"name": have})
            return httpx.Response(200, json=on)
        if not any(label["name"].casefold() == name.casefold() for label in on):
            return httpx.Response(404, json={"message": "Label does not exist"})
        self.items[key]["labels"] = [label for label in on if label["name"].casefold() != name.casefold()]
        return httpx.Response(200, json=self.items[key]["labels"])

    def _paged(self, request: httpx.Request, items: list) -> httpx.Response:
        per_page, page = int(request.url.params.get("per_page", 30)), int(request.url.params.get("page", 1))
        return self._answer(request, items[(page - 1) * per_page:page * per_page])

    def _read(self, request: httpx.Request, rid: int, rest: str) -> httpx.Response:
        nope = httpx.Response(404, json={"message": "Not Found"})
        if (rid, rest) in self.extra:
            return self.extra[(rid, rest)](request)
        if m := re.fullmatch(r"/repositories/[0-9]+/labels/([^/]+)", request.url.raw_path.decode()):
            have = self._find_label(rid, unquote(m[1]))
            return self._answer(request, {"id": 9000 + self.labels[rid].index(have), "name": have, "color": "ededed"}) if have else nope
        if m := re.fullmatch(r"/issues/([0-9]+)", rest):
            return self._answer(request, self.items[(rid, int(m[1]))]) if (rid, int(m[1])) in self.items else nope
        if m := re.fullmatch(r"/pulls/([0-9]+)", rest):
            key = (rid, int(m[1]))
            if key not in self.pulls:
                return nope
            if request.headers.get("accept") == "application/vnd.github.diff":
                if key in self.too_large:
                    return httpx.Response(406, json={"message": "Sorry, the diff exceeded the maximum number of lines (20000)"})
                etag = f'"{hashlib.sha256(self.diffs[key].encode()).hexdigest()[:16]}"'
                if request.headers.get("if-none-match") == etag:
                    return httpx.Response(304, headers={"ETag": etag})
                self.diff_bodies += 1
                return httpx.Response(200, text=self.diffs[key], headers={"Content-Type": "text/plain; charset=utf-8", "ETag": etag})
            return self._answer(request, self.pulls[key])
        if m := re.fullmatch(r"/(issues|pulls)/([0-9]+)/(comments|files|reviews)", rest):
            key = (rid, int(m[2]))
            if key not in self.items:
                return nope
            name = "review_comments" if (m[1], m[3]) == ("pulls", "comments") else m[3]
            return self._paged(request, self.lists.get((*key, name), []))
        if m := re.fullmatch(r"/commits/([0-9a-f]+)/status", rest):
            statuses = self.statuses.get(m[1], [])
            state = "failure" if any(s["state"] == "failure" for s in statuses) else "success" if statuses else "pending"
            return self._answer(request, {"state": state, "sha": m[1], "total_count": len(statuses), "statuses": statuses})
        if rest == "/actions/runs":
            runs = self.runs.get(request.url.params.get("head_sha", ""), [])
            return self._answer(request, {"total_count": len(runs), "workflow_runs": runs})
        return nope

    def _search(self, request: httpx.Request, who: str) -> httpx.Response:
        q = request.url.params["q"]
        names = {n.casefold() for n in re.findall(r"repo:(\S+)", q)}
        seen = {r["id"] for r in self.repos[who]}
        hits = [i for (rid, _), i in self.items.items() if rid in seen and self.find(rid)["full_name"].casefold() in names
                and ("is:pr" not in q or "pull_request" in i) and ("is:issue" not in q or "pull_request" not in i)]
        hits = sorted(hits, key=lambda i: i["updated_at"], reverse=True) + self.stray
        per_page, page = int(request.url.params.get("per_page", 30)), int(request.url.params.get("page", 1))
        return self._answer(request, {"total_count": len(hits), "items": hits[(page - 1) * per_page:page * per_page]})

    def find(self, rid: int) -> dict:
        return next(r for rs in self.repos.values() for r in rs if r["id"] == rid)
