# Security

## Reporting a vulnerability

Report it privately, through GitHub: on loam's GitHub repository (the one this file is in, and the one Settings → About links to), open **Security → Report a vulnerability** (GitHub's private vulnerability reporting). Only the maintainers see the report.

Please don't open a public issue or pull request for it, and don't post it anywhere else until a fix is out.

Say what you found, which version or commit, how to reproduce it, and what an attacker could do with it. A proof of concept helps. Leave out real personal data, tokens and passwords, yours or anyone's.

## What's in scope

- **The app:** the server (`loam/`), the web app (`web/`), its API and MCP endpoint, share links and calendar feeds, login, sessions and TOTP.
- **Its images:** loam's container image (`Dockerfile`), the agent runner's image (`runner/`), and the containers `compose.yml` defines: the orchestrator, the egress proxies and the Docker socket proxy, as configured there.
- **Its scripts:** everything in `scripts/`, including how they store and read secrets in `.env` or Infisical.
- **The browser extension** in `extension/`.

Out of scope: the services loam connects to (your mail host, calendar, Honcho, Infisical, GitHub, the model providers), a host or reverse proxy set up otherwise than the docs say, and what an agent does with access you granted it. A way for an agent to get more than you granted is in scope.

## What to expect

- We confirm we got your report within a week.
- We tell you whether we can reproduce it, and how we plan to fix it.
- We agree a date to publish with you. The fix ships first; the advisory follows, on the repository's Security tab, crediting you unless you'd rather not be named.

loam has few maintainers, so a fix can take a few weeks. There is no bug bounty.

## Supported versions

Only `main` gets security fixes; once releases are published, the latest release does too. Update with `scripts/deploy.sh` ([docs/OPERATIONS.md](docs/OPERATIONS.md#deploy)).
