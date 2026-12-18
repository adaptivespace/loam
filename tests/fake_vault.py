"""A vault's GitHub for tests: a bare repository on disk stands in for the remote, a second clone of it for
Obsidian on your Mac, and a wrapper around the real git for git as loam runs it. The wrapper sends the vault's https
address to the bare repository, and on the commands that reach the remote (clone, fetch, push, ls-remote) answers as
GitHub would when the token is revoked, the network times out or GitHub fails. It logs whether each of those came with
the token in git's environment, never the token itself."""

import shutil
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from loam import db
from loam.config import Settings
from loam.integrations import core, engine, store, vault

URL = "https://github.test/owner/personal.git"
TOKEN = "github_pat_11TESTTOKEN0123456789_abcdefSECRETvalue42"
REAL_GIT = shutil.which("git")

# Personal's layout (owner/personal): emoji folder names, frontmatter, wikilinks, a hidden folder, log.md.
NOTES = {
    "📘 Knowledge/index.md": "---\ntitle: Index\ntype: index\n---\n# Index\n- [[Resulting]]\n- [[Decision log]]\n",
    "📘 Knowledge/Concepts/Resulting.md": (
        "---\ntitle: Resulting\ntype: concept\ntags: [decisions, poker]\ncreated: 2026-09-01\nupdated: 2026-10-20\nsources: [Thinking in Bets]\n---\n"
        "Judging a decision by its outcome. See [[Decision log]] and [[People/Ana Novak|Ana]], [[Decision log#Why]].\n\n"
        "![[chart.png]]\n\n```\n[[Not a link]]\n```\n### Related to\n- [[Decision log]]\n"),
    "📘 Knowledge/Mental Models/Decision log.md": "---\ntitle: Decision log\ntype: mental-model\n---\nWrite decisions down.\n",
    "📘 Knowledge/log.md": "# Log\n## [2026-10-20] ingest | Resulting\n",
    "People/Ana Novak.md": "Ana works on pricing.\n",
    "🏃🏽‍♀️ Personal/diary.md": "Private.\n",
    ".obsidian/workspace.md": "Obsidian's own.\n",
    "Attachments/chart.png": "\x89PNG not really\n",
}
HIDDEN = ["🏃🏽‍♀️ Personal/", "In Progress/"]
APPEND_ONLY = ["📘 Knowledge/log.md"]

WRAPPER = """#!/bin/sh
# git as loam runs it, in tests: each vault address in ./remotes ("<url><TAB><bare repository>") is that repository.
dir=$(dirname "$0")
network=
for a in "$@"; do case $a in clone|fetch|push|ls-remote) network=${{network:-$a}} ;; esac; done
if [ -n "$network" ]; then
  if [ -n "$LOAM_VAULT_TOKEN" ]; then echo "$network token" >>"$dir/calls"; else echo "$network no-token" >>"$dir/calls"; fi
  case $(cat "$dir/mode" 2>/dev/null) in
    timeout) echo "fatal: unable to access 'https://github.test/': Operation timed out after 30001 milliseconds" >&2; exit 128 ;;
    error) echo "fatal: unable to access 'https://github.test/': The requested URL returned error: 500" >&2; exit 128 ;;
    push-error) if [ "$network" = push ]; then echo "fatal: unable to access 'https://github.test/': The requested URL returned error: 500" >&2; exit 128; fi ;;
  esac
  if [ "$network" = push ] && grep -qxF -- "$LOAM_VAULT_TOKEN" "$dir/readonly" 2>/dev/null; then
    echo "remote: Permission to owner/personal.git denied to owner." >&2
    echo "fatal: unable to access 'https://github.test/': The requested URL returned error: 403" >&2
    exit 128
  fi
  if [ -z "$LOAM_VAULT_TOKEN" ] || grep -qxF -- "$LOAM_VAULT_TOKEN" "$dir/revoked" 2>/dev/null; then
    echo "remote: Invalid username or password." >&2
    echo "fatal: Authentication failed for 'https://github.test/'" >&2
    exit 128
  fi
fi
n=0
while IFS='	' read -r url bare; do
  export "GIT_CONFIG_KEY_$n=url.file://$bare.insteadOf" "GIT_CONFIG_VALUE_$n=$url"
  n=$((n + 1))
done <"$dir/remotes"
export "GIT_CONFIG_KEY_$n=protocol.file.allow" "GIT_CONFIG_VALUE_$n=always" "GIT_CONFIG_COUNT=$((n + 1))"
exec {git} "$@"
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run([REAL_GIT, *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "Owner",
                               # no maintenance going on in the background after it returns, as loam's own (vault.DURABLE)
                               "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false",
                               "GIT_AUTHOR_EMAIL": "owner@example.org", "GIT_COMMITTER_NAME": "Owner",
                               "GIT_COMMITTER_EMAIL": "owner@example.org"}).stdout


class VaultRemote:
    """The contract suite's remote for the vault kind, and the vault tests' (tests/test_vault.py)."""

    a_key = "📘 Knowledge/Concepts/Resulting.md"
    body = {"kind": "vault", "config": {"url": URL, "hidden_paths": HIDDEN, "append_only_paths": APPEND_ONLY},
            "secret_refs": {"token": "TEST_VAULT_TOKEN"}}
    transport = None

    def __init__(self, monkeypatch, url: str = URL, token: str = TOKEN, env: str = "TEST_VAULT_TOKEN", alongside: "VaultRemote | None" = None,
                 notes: dict[str, str] | None = None):
        """`alongside`: another vault's remote whose git this one shares (two vaults on two accounts). `notes`: what
        the repository holds at first (Personal's layout unless given)."""
        self.root = Path(tempfile.mkdtemp(prefix="vault-remote-"))
        self.bare, self.mac = self.root / "remote.git", self.root / "mac"
        self.bin = alongside.bin if alongside else self.root / "bin"
        self.url, self.token = url, token
        git(self.root, "init", "-q", "--bare", "-b", "main", str(self.bare))
        git(self.root, "clone", "-q", str(self.bare), str(self.mac))
        for path, text in (NOTES if notes is None else notes).items():
            (self.mac / path).parent.mkdir(parents=True, exist_ok=True)
            (self.mac / path).write_text(text)
        self.commit("Personal as it is")
        if not alongside:
            self.bin.mkdir()
            wrapper = self.bin / "git"
            wrapper.write_text(WRAPPER.format(git=REAL_GIT))
            wrapper.chmod(0o755)
            monkeypatch.setattr(vault, "GIT", str(wrapper))
        with open(self.bin / "remotes", "a") as f:
            f.write(f"{url}\t{self.bare}\n")
        monkeypatch.setenv(env, token)
        self.body = {**self.body, "config": {**self.body["config"], "url": url}, "secret_refs": {"token": env}}

    # Obsidian on your Mac: edits, commits and pushes, as the Obsidian Git plugin does.

    def commit(self, message: str = "vault backup") -> None:
        git(self.mac, "add", "-A")
        git(self.mac, "commit", "-q", "-m", message)
        git(self.mac, "push", "-q", "origin", "HEAD:main")

    def pull(self) -> None:
        git(self.mac, "pull", "-q", "--no-rebase", "origin", "main")

    def write(self, path: str, text: str, message: str = "vault backup") -> None:
        self.pull()
        (self.mac / path).parent.mkdir(parents=True, exist_ok=True)
        (self.mac / path).write_text(text)
        self.commit(message)

    def read(self, path: str) -> str:
        return git(self.root, "--git-dir", str(self.bare), "show", f"main:{path}")

    def raw(self, path: str) -> str:
        """As `read`, byte for byte: a CRLF stays one (`git` reads with universal newlines), bytes that aren't UTF-8 too."""
        return subprocess.run([REAL_GIT, "--git-dir", str(self.bare), "show", f"main:{path}"], cwd=self.root, check=True, capture_output=True,
                              env={"PATH": "/usr/bin:/bin", "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1"}).stdout.decode("utf-8", "surrogateescape")

    def log(self, *args: str) -> str:
        return git(self.root, "--git-dir", str(self.bare), "log", *args, "main")

    # What the contract suite does to every remote.

    def edit(self):
        self.write(self.a_key, NOTES[self.a_key].replace("title: Resulting", "title: Resulting (renamed)"))

    def delete(self):
        self.pull()
        git(self.mac, "rm", "-q", "--", self.a_key)
        self.commit("remove")

    def _mode(self, mode: str | None) -> None:
        (self.bin / "mode").write_text(mode or "")

    def timeout(self):
        self._mode("timeout")

    def server_error(self):
        self._mode("error")

    def push_error(self):
        self._mode("push-error")

    def read_only(self, token: str | None = None):
        """The host takes this token (the vault's own unless given) for reading, and refuses it a push, as GitHub does
        a token without Contents: Read and write."""
        with open(self.bin / "readonly", "a") as f:
            f.write((token or self.token) + "\n")

    def unauthorized(self, token: str | None = None):
        """The host refuses this token (the vault's own unless given) altogether: revoked, or never one of its own."""
        with open(self.bin / "revoked", "a") as f:
            f.write((token or self.token) + "\n")

    # The suite resets a breakage with `remote.fail, remote.status = None, 200`.
    fail = property(lambda self: None, lambda self, value: self._mode(None) if value is None else None)
    status = property(lambda self: 200, lambda self, value: self._mode(None) if value == 200 else None)

    def calls(self) -> list[str]:
        f = self.bin / "calls"
        return f.read_text().splitlines() if f.exists() else []

    @property
    def secret_values(self):
        return [TOKEN, "SECRETvalue42"]



# A vault at scale: what a tool's answer must fit with. 2,000 typed notes in emoji folders, each linking to the
# first (a hub with 2,000 backlinks) and two others, and the notes that grow with a vault. Made up, and the same on every
# call: `large_notes()` is a VaultRemote's `notes`, LARGE_CONFIG its vault's configuration.
HUB = "📘 Knowledge/Concepts/🧩 Concept 0000.md"
INDEX = "📘 Knowledge/index.md"        # 1,500 rows, about 400 KB
LOG = "📘 Knowledge/log.md"            # append-only, about 300 KB
DAILY = "Daily/2026-11-09.md"       # about 60 KB
HUGE = "Archive/Export.md"          # about 3 MB: over vault.NOTE_MAX
SOURCE = "Inputs/Reading notes.md"  # names 300 notes by their titles
KINDS = (("Concepts", "concept", "🧩 Concept"), ("People", "person", "👤 Person"), ("Projects", "project", "🚀 Project"),
         ("Mental Models", "mental-model", "🧭 Model"))
LARGE_CONFIG = {"index_paths": [INDEX], "append_only_paths": [LOG], "lint_paths": ["📘 Knowledge/"], "summary_paths": ["📘 Knowledge/"]}


def large_title(i: int) -> str:
    return f"{KINDS[i % 4][2]} {i:04}"


def large_path(i: int) -> str:
    return f"📘 Knowledge/{KINDS[i % 4][0]}/{large_title(i)}.md"


def large_notes() -> dict[str, str]:
    notes = {}
    for i in range(2_000):
        title, kind = large_title(i), KINDS[i % 4][1]
        notes[large_path(i)] = (
            f"---\ntitle: {title}\ntype: {kind}\ntags: [scale, {kind}]\ncreated: 2026-01-01\nupdated: 2026-10-20\n"
            f"summary: The made-up {kind} number {i}, for answers at scale.\n---\n# {title}\n"
            + f"A made-up note about {title}, with words to find: decision, outcome, résumé, naïve. " * 8
            + f"\n\n### Related to\n- [[{large_title(0)}]]\n- [[{large_title((i + 1) % 2_000)}]]\n- [[{large_title((i + 7) % 2_000)}]]\n")
    rows = "".join(f"| [[{large_title(i)}]] | {KINDS[i % 4][1]} | The made-up note number {i}, in one line: "
                   + "a summary as long as a real one, as an index keeps it for each of its notes and their kind. " * 2 + "|\n" for i in range(1_500))
    notes[INDEX] = "---\ntitle: Index\ntype: index\n---\n# Index\n| Note | Type | Summary |\n|---|---|---|\n" + rows
    notes[LOG] = "# Log\n" + "".join(f"## [2026-10-{1 + i % 28:02}] ingest | {large_title(i)}\n- Filed from a made-up source; updated two"
                                     " notes and linked them both ways.\n" for i in range(2_550))
    notes[DAILY] = "# 2026-11-09\n" + "".join(f"- {h:02}:{m:02} A made-up line of a long day, about [[{large_title(h * 60 + m)}]].\n"
                                              for h in range(24) for m in range(0, 60, 2) for _ in range(9))[:60_000]
    notes[HUGE] = "---\ntitle: Export\n---\n" + "An exported line, far too long a note to read whole. 🗄️\n" * 52_000
    notes[SOURCE] = "# Reading notes\nNotes from a long read that names many notes: " + ", ".join(large_title(i) for i in range(300)) + ".\n"
    return notes


def kept_in_loam(db_path: str, notes: dict[str, str]) -> Path:
    """A notes base kept in loam (ADR 0072) in this database and beside it, with these notes in one commit, synced; its folder.
    For the scripts' tests, which have no app."""
    env = engine.Env(Settings(db_path=db_path, scheduler=False), None)
    with closing(db.connect(db_path)) as conn:
        row = store.create_integration(conn, kind="vault", name="Notes", permission="read_write", default_tags=[],
                                       config={"local": True}, secret_refs={})
        ctx = engine.make_ctx(env, row, [])
        [source] = store.upsert_sources(conn, row["id"], vault.Vault().discover(ctx))
        vault.Repo(ctx).init()
        for path, text in notes.items():
            (ctx.workdir / path).write_text(text)
        git(ctx.workdir, "add", "-A")
        git(ctx.workdir, "commit", "-q", "-m", "Notes")
        pulled = vault.Vault().pull(ctx, core.SourceState(source["remote_id"]), engine.window(env.now()))
        store.apply_pull(conn, source, vault.Vault, pulled)
        store.update_integration(conn, row["id"], {"enabled": True})
    return ctx.workdir
