<h1><picture><source media="(prefers-color-scheme: dark)" srcset="docs/brand/loam-lockup-dark.svg"><img alt="loam" src="docs/brand/loam-lockup-light.svg" width="200"></picture></h1>

loam is a self-hosted horizon planner for one person. You keep goals for the day, the week, the month, the quarter, the year and your life, side by side, and see how today's work adds up to the rest.

It runs on a computer of yours: one container, one SQLite file. Calendars, mailboxes, a reader for newsletters and saved pages, notes in a git repository, and AI agents that take on tasks are all optional. loam works without any of them.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/horizons-dark.png"><img alt="loam's Horizons page: today's tasks beside the week, the month, the quarter and the year, with made-up example goals" src="docs/readme/horizons.png"></picture>

In the Reader, select a passage and it's highlighted. At the article's end, Add to knowledge queues it for an agent, which files it in your notes that evening, starting from your highlights. You can add a line on why it matters.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/reader-highlight-dark.png"><img alt="An article in the Reader, a passage just highlighted with the mouse, and a toast saying Highlighted, with Undo" src="docs/readme/reader-highlight.png" width="49%"></picture> <picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/reader-add-dark.png"><img alt="The article's highlights at its end, and Add to knowledge with why it matters: For chapter 3 of the book" src="docs/readme/reader-add.png" width="49%"></picture>

In your notes, select a passage and ask an agent about it. It answers beside the note, and a change it proposes is yours to apply.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/notes-select-dark.png"><img alt="A note on compost, a passage of it selected, and its menu offering Ask an agent" src="docs/readme/notes-select.png" width="49%"></picture> <picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/notes-agent-dark.png"><img alt="The panel beside the note: a request to make the passage more concrete, the agent's answer, and its proposed change with Apply to note" src="docs/readme/notes-agent.png" width="49%"></picture>

## Start

You need Docker, git and a Linux or macOS computer. Then, in a copy of this repository:

```bash
scripts/first-start.sh
```

It makes loam's key, starts loam and prints a setup link. Open it in Chrome or Firefox, and choose a password and an authenticator. [docs/INSTALL.md](docs/INSTALL.md) walks through it, and on to your phone, backups and updates.

From loam's first release on, `install.sh` from the release installs it with Docker alone, no copy of the repository needed ([INSTALL.md, Quick install](docs/INSTALL.md#quick-install-from-a-release)).

## Docs

- [INSTALL.md](docs/INSTALL.md): install, first login, HTTPS, backups, updates, the optional services and agents.
- [OPERATIONS.md](docs/OPERATIONS.md): running it day to day: updates and rollback, backup and restore, tokens, each source and add-on, and emergencies.
- [API.md](docs/API.md): the API and MCP endpoint, for agents and scripts of yours.
- [INTEGRATIONS.md](docs/INTEGRATIONS.md): adding a kind of source.
- [DESIGN.md](docs/DESIGN.md) and [adr/](docs/adr): the design rules and the decisions behind them.
- [UI.md](docs/UI.md): how every page of the web app is laid out.
- [CONTRIBUTING.md](CONTRIBUTING.md): building, testing, and sending a change.
- [RELEASING.md](docs/RELEASING.md): versions, releases, and the image's licence notices.
- [SECURITY.md](SECURITY.md): reporting a vulnerability.

## Licence

Copyright (C) 2026 B. Suichies

loam is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

loam is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.

You should have received a copy of the GNU Affero General Public License along with loam ([LICENSE](LICENSE)). If not, see <https://www.gnu.org/licenses/>.

Anyone who uses loam over a network gets its source from Settings → About, which links to the code of the version running (the licence's section 13). loam's image carries the licence and notice texts of everything it ships in `/usr/share/licenses/loam/`, listed in its `NOTICE`.
