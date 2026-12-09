# Contributing to loam

Thank you for helping. This page says how to build and test loam, what a change must pass, how commits and pull requests look here, and the two rules every change keeps: the licence, and nothing personal in the tree.

For a security problem, don't open an issue: see [SECURITY.md](SECURITY.md).

## Build and test

You need [uv](https://docs.astral.sh/uv/), Node 24, `make` and [shellcheck](https://www.shellcheck.net/).

```bash
make test-gate   # the fast gate, under 2 minutes: run it before every pull request
make test        # pytest (a worker per core), svelte-check and vitest
make e2e         # build the web app, then the Playwright specs (once first: cd web && npx playwright install chromium)
make dev         # the API on :8484 with .data/loam.db; then cd web && npm run dev for the web app on :5173
```

`make dev` needs a key in your shell first, as `scripts/first-start.sh` makes one:
```bash
export LOAM_TOTP_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
```

`make dev` refuses `.data/loam.db` once a branch with a new migration has run on it and you're back on one without it ("This database was migrated by a newer loam"): go back to that branch, or start over with `rm .data/loam.db*`.

While you work, run the tests of what you change: `uv run pytest tests/test_goals.py`, or `cd web && npx playwright test focus.spec.ts`. Run `uv sync` once in a fresh checkout before a targeted Playwright run.

**The gate** (`make test-gate`) holds the checks that read every table, migration, MCP tool, route or script at once, plus `svelte-check`, shellcheck on every script (`make lint-sh`) and the licence of every dependency (`make licences`). A change anywhere can break them, and no targeted set includes them, so run the gate with your targeted tests before you ask for a review. CI, on GitHub's runners, runs the gate on every pull request, and then the full suites side by side, pytest's and Playwright's each in shards (`make test-py SHARD=2/3` runs the second of three). A pull request that changes a runtime's pin in `runner/Dockerfile`, or the code `tests/test_runtimes.py` checks, runs `make runtime-check` too (`.github/workflows/runtime-check.yml` lists the paths). Dependabot proposes dependency updates once a week.

**Tests run in parallel.** pytest starts a worker per core (pytest-xdist); `N=4` takes four, and `make test-py N=0` runs in one process, for a debugger. Playwright runs four workers; `make e2e N=1` runs one. Each worker is a process of its own, so a test must own what it touches:
- a file under `tmp_path`, never a fixed path;
- a port the OS gives it (bind port 0), never a fixed one;
- an environment variable set through `monkeypatch`, never `os.environ[…] =`;
- in Playwright, what a spec reads it sets up itself, and what would get in another spec's way it cleans up. Each worker has a loam server of its own (`web/e2e/loam.ts`), but which specs ran on it before changes from run to run.

The e2e servers get only a few variables from your shell (`PATH`, `HOME`, the XDG and uv ones, the locale and the proxy variables), never a token or a `.env`, and they run in UTC. To give them a setting on purpose, prefix it: `E2E_LOAM_READING_IMAGES_MB=64 make e2e`.

## What a change keeps

- **The design rules** in [docs/DESIGN.md](docs/DESIGN.md), and the decisions in [docs/adr/](docs/adr). A significant decision gets an ADR of its own, in the form the others use (context, facing, we decided for, and neglected, to achieve, accepting that).
- **Every manual step is a script.** A change that needs someone to do something by hand adds a script in `scripts/` for it, which takes its values as arguments and has `--help`, and a step in [docs/OPERATIONS.md](docs/OPERATIONS.md) that runs it. `tests/test_scripts.py` checks the scripts' rules and that the guides leave nothing to type by hand.
- **A step an update needs from you,** one no script can take (a setting in `.env` to change first, say), is a file of its own in `install/actions/`, in the same pull request: one line of plain words. The release ships it and `update.sh` shows it ([RELEASING.md](docs/RELEASING.md#steps-an-update-needs-from-you)).
- **Docs that match.** A new route or MCP tool is in [docs/API.md](docs/API.md) (the gate checks the tools); a new integration follows [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).
- **Ids are never reused** (DESIGN.md), and a migration keeps its name and number once it has shipped.

## Commits and pull requests

- One topic per pull request, small enough to review.
- Subjects say what changed, in plain words, with the area first and the issue last: `Reader: a saved page keeps its title when the site sends none (#123)`. A fix from a review says so: `(#123 review)`.
- Bring a branch up to date by merging `main` into it, not by rebasing a branch others may have reviewed.
- The pull request's body says what changed and why, and how you tested it. `Closes #123` when it finishes an issue, `Part of #123` when it doesn't.
- CI must be green, and a reviewer approves, before a merge.
- Maintainers' tools, which read GitHub through `gh`: `scripts/ci-current.sh` (may this pull request merge, as far as CI goes), `scripts/merge-latency.sh` (how long reviewed pull requests wait to merge) and `scripts/personal-terms-secret.sh` (sets the personal check's CI secret from a terms file).

## Licence of contributions

loam is licensed under the GNU Affero General Public License, version 3 or (at your option) any later version (AGPL-3.0-or-later, [LICENSE](LICENSE)). Contributions are accepted under the same licence: inbound = outbound. By opening a pull request you agree that your contribution is licensed under AGPL-3.0-or-later. There's no separate contributor agreement.

A new dependency must have a licence the AGPL allows: `make licences` checks every one. It also checks that every package the image ships carries its licence text, which the image's notices need ([RELEASING.md](docs/RELEASING.md#licence-notices)); one that carries none gets its text in `scripts/licence-texts/`.

## Nothing personal in the tree

loam is public, and the tree holds nothing of any one person's setup: no real names, addresses, domains, timezones, employers, machines or accounts. What an instance needs of that is configuration (Settings, `.env`, `compose.override.yml`).

Examples in code, docs and tests use neutral values: the owner is `owner`, an agent is `assistant`, a domain is `example.org` or `example.com`, a company is `Example Co`, and a timezone is `UTC` unless a test is about zones.

CI runs [gitleaks](https://github.com/gitleaks/gitleaks) over the tree. `scripts/personal-check.sh` checks the tree for terms you list in a file outside it, and prints only the file and line of each hit, never the term:
```bash
scripts/personal-check.sh ~/my-terms
```
