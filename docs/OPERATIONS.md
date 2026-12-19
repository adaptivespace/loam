# Operating loam

How to run loam once it's installed ([INSTALL.md](INSTALL.md) gets you there): updates, backups, tokens, the optional sources and agents, and what to do when something goes wrong.

Steps have labels, such as B4 or H14. Scripts, error messages and the code cite them, so a label always means the same step. Some labels are missing: those steps were one-off changes for an existing instance, and they're done.

**Every command is a script** in `scripts/`. Run it on **loam's host**, from your loam checkout. Each one:
- checks what it needs first (the container is running, `infisical` is logged in when this checkout uses it, the file exists) and stops with the reason if something's missing
- asks for anything it needs, and never shows a secret you type or paste
- says what it's about to do and asks before anything destructive; `--yes` skips the question, for scripts that run unattended
- ends with `OK: …`, or `FAILED: …` and a non-zero exit code
- is safe to run again
- explains itself with `--help`

**Secrets** go into **`.env`** in the checkout, or into Infisical if you linked this checkout to it (INSTALL.md, "Secrets: .env or Infisical"), always through a script. A checkout with `.infisical.yaml` or `.infisical.json` uses Infisical's project folder **`/loam`** (env `prod`), and a script stops with "run 'infisical login'" while the CLI can't read it; it never falls back to `.env`. A checkout without either uses `.env`. Infisical's folders (`/loam`, `/loam/integrations`, `/loam/agents`) are all one file there ([ADR 0026](adr/0026-env-file-without-infisical.md)): `.env` holds the secrets in plain text, readable only by you (mode 600), and loam reads them when it starts. Where a step below says `/loam/integrations`, read `.env` if you don't use Infisical. Names starting `LOAM_` or `INFISICAL_` are loam's own settings, and `CLAUDE_CODE_OAUTH_TOKEN` is for agent runs only: an integration can't use them as its secret, and Settings → Secrets doesn't save the Claude token; any other variable in `.env` can be named by an integration. An integration's secret can also be saved in the browser, in **Settings → Secrets**: loam keeps it in its database, encrypted with a key derived from `LOAM_TOTP_KEY`, and asks for a fresh 6-digit code for every change ([ADR 0061](adr/0061-loams-own-secret-store.md)). A name set in `.env` or Infisical wins over it, and can't be saved there. Never paste secret values into chat, the repository or an issue. Steps in a web UI (Infisical, Outlook, Apple, GitHub) stay as instructions.

**Only what you use.** loam needs Docker and nothing else. Each outside service is optional and has a section of its own: skip the sections of those you don't use. The one call loam makes of its own accord: a quick install asks `api.github.com` once a day whether a newer release is out ([§Deploy](#deploy)), which Settings → About turns off.

| Section | Steps | For |
|---|---|---|
| [Deploy](#deploy) | §Deploy | Updating loam, and going back |
| [B. Running it](#b-running-it) | B1, B3–B5 | Starting it, checking it from outside, backups and restores |
| [C. API tokens](#c-api-tokens) | C1–C3 | A token for an agent or a script of yours |
| [D. A calendar link](#d-a-calendar-link-read-only) | D1–D5 | A calendar that publishes an ICS link (Outlook's, say) |
| [E. A read/write calendar](#e-a-readwrite-calendar-caldav) | E1–E6 | A CalDAV calendar (iCloud, Fastmail) |
| [G. Shared calendars](#g-shared-calendars) | G1–G4 | Your goals as a calendar others subscribe to |
| [H. Agent runs](#h-agent-runs) | H1–H4, H7–H10, H12, H14 | Agents that run in Claude Code, OpenCode or Codex |
| [I. Email accounts](#i-email-accounts) | I1–I5, I7, I8 | Mailboxes an agent reads or sends from |
| [J. The Reader](#j-the-reader) | J4–J7, J11–J13 | Share links, newsletters, saved pages, feeds, Kindle and Snipd highlights, old notes linked to your reading |
| [K. Daily briefing](#k-daily-briefing) | K1, K2, K4 | A morning mail from an agent |
| [L. Agent memory](#l-agent-memory) | L1–L3, L12, L14–L17 | Memory for agents, through a Honcho of yours |
| [M. Vaults](#m-vaults) | M1–M3 | Notes in a git repository (an Obsidian vault, say) |
| [O. Granola](#o-granola-meetings) | O1–O5 | Meeting notes from Granola |
| [P. Skills](#p-skills) | P2, P4 | Skills for agents |
| [Q. Mattermost](#q-mattermost) | Q1–Q3 | An agent's Mattermost bot |
| [R. GitHub](#r-github) | R1–R5 | Your GitHub accounts, read by loam, the agents that read them and comment, open issues, label and review as you, and the check by hand of loam's writes |
| [Timezone](#timezone) | | loam's clock |
| [F. Emergencies](#f-emergencies) | §F | A forgotten password, a lost phone, a leak, a broken update |

## Deploy

**When:** to update loam to the latest `main`, and after you merge a change of your own into it.

A quick install, from a release, updates with `~/loam/update.sh` instead ([INSTALL.md](INSTALL.md#quick-install-from-a-release)). **Settings → About says when a newer release is out:** once a day, loam asks GitHub, unauthenticated, for the newest release of its repository (`GET https://api.github.com/repos/<owner>/<name>/releases/latest`, `LOAM_SOURCE_URL`'s), and downloads the release's `actions.txt` from `github.com` when it has one: the steps each version needs by hand, which About lists for every version after yours, beside the update command. If a check fails, About says why and when one last worked; nothing waits for it, and the next is a day later. To stop it, untick **Check for a newer release once a day** on Settings → About: loam then asks nothing. A checkout, like this one, never asks: About says it follows `main` and updates with `make deploy` ([ADR 0069](adr/0069-a-daily-check-for-a-newer-release.md)).

```bash
make deploy        # or scripts/deploy.sh
```

It refuses to run if you're not on `main` or have uncommitted changes. Then it:
- pulls `main` (fast-forward only); if that brought a new `scripts/deploy.sh`, the new one does the rest;
- stops, before it touches loam, if the new `compose.yml` (with your `compose.override.yml`) would take loam off a Docker network it's on: it names the network, and `scripts/keep-networks.sh` keeps loam on it, in `compose.override.yml` (`scripts/up.sh` checks the same);
- stops if it would move loam's clock to another timezone (see [Timezone](#timezone));
- builds the new image as `loam:candidate`, and loads loam once in a throwaway container;
- backs up the live database to `~/loam-backups/loam-<date>-<time>-before-<rev>.db`, because migrations run when the new code starts (`LOAM_BACKUP_DIR` saves elsewhere). It takes the backup from loam's volume, in a throwaway container of the new image that only makes the copy, so it works the same whether loam runs, is stopped, crash-loops, or has no container after `docker compose down`;
- in another throwaway container, runs the new code's start on a copy of that backup: the migrations, then what settles and purges the database. A migration that fails on your data, or a later step of the start that fails, shows there and not in a loam that won't start. Nothing opens the live database, and the backup is only read. Only a first start, with no container and no database yet, has nothing to check, and it says so. With loam's container there but no database in the volume this checkout's `docker compose` mounts (another checkout, or another `COMPOSE_PROJECT_NAME`), it stops;
- stops if either fails, with the running loam untouched and `loam:previous` still the version before it, so `scripts/rollback.sh` still goes back one. Stopped before the restart (Ctrl-C, say), it leaves loam and both tags the same way, and says to run it again. The checkout is on the new code either way, but `scripts/up.sh` doesn't build it: it starts loam as it runs (B1);
- keeps the image loam runs as `loam:previous` (not when the new image holds the same code, as after a docs- or tests-only change: then nothing restarts; nor when loam wasn't healthy, so that a deploy fixing a version that won't start keeps the last one that worked);
- moves the new image onto `loam:local`, restarts loam and waits up to 2 minutes for it to report healthy;
- checks loam answers at its address, `LOAM_PUBLIC_URL`. On a local install without one, set it once: `scripts/https.sh off http://localhost:8484`.

You should see `OK: deployed <rev>: <commit subject>`.

The deploy doesn't rebuild the agent runner. When its list of commits changed anything under `runner/` (a runtime's new version, the runner's entrypoint, the egress lists), do [H8](#h8-after-an-update-that-changed-the-runner): until then the runner can run older code than loam expects, and loam's list of OpenCode's models can differ from the runner's OpenCode.

If it stops at `Start the new code on a copy of the database`, nothing changed: loam runs as it was, on its database as it was. The error above it names the migration, or the step of the start, and what failed.

If the new version doesn't become healthy, the script prints its log and the path of the backup. Go back to the previous version:
```bash
scripts/rollback.sh
```
Rolling back the image is usually enough, and keeps what was written since the deploy. loam refuses to start on a database a newer version migrated, so `scripts/rollback.sh` first has the previous version accept exactly the migrations it doesn't have; it says which, and they stay accepted until a version that has them starts. If the new version damaged data, or the previous one can't run on its migrations, roll back first, then restore the backup with `scripts/restore.sh` and that file (restored while the new version is the image, the backup would be migrated again). A backup made while the rolled-back version runs holds the migrations it accepted, so that version's restore (`scripts/restore.sh`) refuses it: restore it with the newer version.

A rollback to a version from before the app shell leaves its service worker in browsers that loaded loam since: online nothing changes, but offline, or while loam answers 5xx, they show the rolled-back-from build's page until a version with it is deployed again. Never delete `web/public/sw.js` to be rid of it: ship one that unregisters itself ([ADR 0053](adr/0053-an-app-shell-service-worker.md)). A rollback to a version from before the offline view leaves what it kept in those browsers' IndexedDB, read by nothing, until a logout on a version with it ([ADR 0055](adr/0055-an-offline-view-in-indexeddb.md)).

Until a deploy brings new code, loam stays on the version you rolled back to: `scripts/up.sh` (after a changed secret, say) starts it again, as it never builds once loam has an image (B1). `make deploy` moves on, once `main` has the fix; a deploy of a revert, whose image holds the code loam runs, keeps it there.

The `before-<rev>` backups are never deleted; delete old ones when you like. The 14-day rotation of `scripts/backup.sh` (B4) only touches its own daily `loam-<date>.db` files.

The scripts start the profiles `core` (loam) and `runners` (the egress proxies and the socket proxy, once their containers are there, from H4), and `orchestrator` once H14 switched it on. Start and deploy loam with the scripts only (`scripts/up.sh`, `make deploy`): a plain `docker compose up` starts nothing, and one with profiles you name runs the release's image (`ghcr.io/adaptivespace/loam`), not the `loam:local` the scripts build, and, if you keep them in Infisical, without its secrets.

---

## B. Running it

### B1. Start or restart loam
```bash
scripts/up.sh
```
It starts loam on the image it has, `loam:local`, with `compose.yml` and your `compose.override.yml`, if you have one (a reverse proxy, the HTTPS ports, a network of your host: INSTALL.md), with the secrets from `.env` or Infisical. Your data stays in loam's Docker volume. It waits until loam is healthy, then checks loam answers at `LOAM_PUBLIC_URL`. You should see `Not built: loam starts on loam:local …`, `Healthy after …s.`, the three URL checks, and `OK: loam is up at https://loam.example.com` (your address).

It doesn't build or pull: that image is the version `make deploy` checked on a copy of your database and started, or the one `scripts/rollback.sh` went back to. New code comes with §Deploy only. The checkout may hold code no deploy checked: one that refused its new code, or was stopped, has pulled it already, and so has a `git pull` of your own. Built here, it would run its migrations on your live database unchecked. Only the first start, with no image yet, builds it from this checkout.

Run it after you change a secret or a setting: loam reads them only when it starts.

### B3. Check it from outside
**When:** loam is reachable from other devices (INSTALL.md, "HTTPS" or "Behind your own reverse proxy").
```bash
scripts/check-live.sh
```
You should see `/health → 200`, `/ui/api/me → 401`, `/api/v1/me → 401`, `/s/… → 404 with the share page's headers` and `OK: https://loam.example.com answers as expected` (your address).

Then on your **phone, on mobile data (Wi-Fi off)**, open your address and log in.

**Lockout check:** on the phone (still on mobile data), enter a wrong password 10 times. Then log in from your laptop on Wi-Fi. The laptop must still work: only the phone's address is locked, not everyone's. Run `scripts/check-live.sh` again: under **Last failed logins**, each line's `ip=` must be the phone's public address (compare with what https://ifconfig.me shows on the phone), not a `192.168.x.x` Docker address. If it's a Docker address, your proxy's address isn't in `LOAM_TRUSTED_PROXY`. If it's your Cloudflare Tunnel's (a Docker address too) or one of Cloudflare's, Cloudflare sits in front of your proxy and `LOAM_TRUSTED_PROXY` doesn't end in `,cloudflare`. INSTALL.md, "Behind your own reverse proxy", says how to set either. Skip this check, and the mobile data, when every device reaches loam through one address anyway: with `LOAM_HTTPS=internal` on your network or tailnet, behind Tailscale Serve, or on Docker Desktop. There, one device's failed logins lock out all of them until the lockout ends or `scripts/unlock.sh` ends it (INSTALL.md, "HTTPS"). The phone unlocks by itself after 15 minutes, or at once with:
```bash
scripts/unlock.sh
```

### B4. Back up every night
```bash
scripts/backup.sh
```
It backs up the database inside the container (SQLite's online backup, safe while loam runs), copies it to `~/loam-backups/loam-<today>.db`, checks the copy with `PRAGMA integrity_check`, and then deletes the daily copies there that are older than 14 days. A failed run never replaces a good copy. Then it copies the attachments it doesn't have yet into `~/loam-backups/attachments/`, each checked against the sha256 loam stored (files never change, so one copy is enough), and checks every attachment in loam the same way. The notes kept in loam ([ADR 0072](adr/0072-a-notes-base-kept-in-loam.md)) are in that copy, with their history and images, checked before it's saved; git vaults aren't, their git host has them. If the notes can't be read, it says `loam backup failed` with why above it and makes no copy: loam names the folder on the notes' page (Settings → Sources), and a restore (B5) is the way back. You should see `OK: backed up to /…/loam-backups/loam-<today>.db (0 older copies deleted, 0 new attachments)`. `--dir` (or `LOAM_BACKUP_DIR`) saves elsewhere.

If it ends `FAILED: … attachments are missing or damaged in loam`, the database copy is still saved; it lists the files. Put them back from the backup's copies:
```bash
scripts/restore.sh --attachments
```
It puts back each missing or damaged file it has a good copy of, checked against its sha256, and changes nothing else. The backup keeps the copy of an attachment you delete; the `attachments` folder only grows.

For a nightly run, call it from a scheduled job (cron, launchd, or the backup script your machine already runs). Print the exact line, with this checkout's path in it:
```bash
scripts/backup.sh --help
```
Copy its last line into that job, with the folder you want after `--dir`. In a script with its own destination, put that script's variable there, in quotes: if the variable is ever empty, the backup fails instead of writing somewhere unexpected. Run it once by hand and look for the `OK: backed up to …` line.

**loam's own nightly backup.** loam can also back itself up, with no scheduled job of yours, into the folder `LOAM_BACKUP_DIR` names, which `compose.yml` mounts into its container at `/backups`. It takes one at its first start, then every night at 03:00 in loam's timezone, and keeps the newest 14. **Settings → Backups** changes both, shows how the last one went and the command that puts it back, and Setup's **Backups** item is done while the last one worked. Each is `loam-<UTC date>-<time>Z-scheduled.db`, made and checked as `loam backup` makes and checks it (SQLite's online backup, which never holds up a write, and `PRAGMA integrity_check` before it's in place), and the attachments it doesn't have yet go into the same `attachments/` folder as `scripts/backup.sh`'s, each checked against its sha256; every attachment in loam is checked too. It deletes only its own `…Z-scheduled.db` files older than the one it just made, so a name dated later (a clock that ran ahead, or a file someone else put there) never pushes real backups out: `scripts/backup.sh`'s `loam-<date>.db`, the `before-<rev>` and `before-<version>` backups, the attachments and anything else in the folder stay. A file it can't delete is left, and logged. Give each loam a backup folder of its own: two in one folder would count each other's backups as their own. A backup that couldn't be written is tried again an hour later, and Settings says why in plain words: on Linux, loam's container runs as user 10001, so the folder must be writable for it (`chmod 1777 <folder>`; `install.sh` makes the folder that way). A quick install sets `LOAM_BACKUP_DIR` (`install.sh` asks for it), so it backs up this way from its first start. Right after each nightly backup that made its copy, git tidies the notes kept in loam (`git gc --auto`, under their run lock: a save in those seconds waits); without a backup folder, at the backup's time all the same. The backups are readable by anyone who can reach the folder (on Linux it's writable for everyone, sticky): keep it inside a home only you can enter, which `ls -ld ~` shows (`drwx------` or `drwxr-x---`).

**How it relates to `scripts/backup.sh` in a checkout.** `compose.yml` mounts `LOAM_BACKUP_DIR` only when it's set where `docker compose` reads it: `.env` in the checkout, Infisical's `/loam`, or the shell the scripts run in. Unset, loam takes no backup of its own (Settings and Setup say no backup folder is set), and a scheduled `scripts/backup.sh`, as above, backs this checkout up as before. Set, loam backs itself up every night as well, so a scheduled `scripts/backup.sh` takes a second copy of the database each night into the same folder, under its own name. The attachments are copied once and serve both, if loam can write to `attachments/`: on Linux, one `scripts/backup.sh` made first is yours alone, and Settings then says loam's attachments couldn't be copied. Keep one of the two: take `scripts/backup.sh` off your schedule and let loam back up alone, or keep `LOAM_BACKUP_DIR` out of what compose reads and give `scripts/backup.sh` its folder with `--dir`. Restoring is the same for both: `scripts/restore.sh` lists every `loam-*.db` in the folder, and puts back the attachments from the `attachments/` beside them.

The backup is a complete copy, including your password hash, the encrypted authenticator secret and the secrets saved in Settings → Secrets, encrypted (ADR 0061). It doesn't hold `LOAM_TOTP_KEY`, so none of them can be read from the backup alone: keep a copy of `.env` (or your Infisical project) somewhere safe too. For a readable copy of just your goals, occurrences, tags and comments (no credentials), any time:
```bash
scripts/export.sh
```
You should see `OK: exported to /…/loam-backups/loam-<today>.json (… bytes)`.

### B5. Restore drill (once, so you know it works)
Do it right after B4, and don't change anything in loam while it runs.
```bash
scripts/restore-drill.sh
```
It adds a test attachment (on a goal it deletes at once, so it shows nowhere and goes at the purge 30 days later), backs up (B4), checks the copy, deletes the test attachment's file in loam on purpose, then shows what the restore will do and asks. It copies the backup into the container, restores it while loam runs (loam keeps the data it replaces as `/data/loam-before-restore-<time>.db`; a loam that isn't healthy, still starting say, is stopped and restored from a throwaway container instead, which keeps it the same way), restarts loam, waits until it's healthy, removes the copy, and puts back every attachment the restored data refers to that's missing or damaged, from `~/loam-backups/attachments/`, checked against its sha256. `loam restore` checks the file first (integrity, a loam database, not from a newer version) and refuses anything wrong without touching your data. A restore that fails for another reason (a full disk, a permission error) says `the restore failed` with the error above it, never that the backup was refused: fix that cause and run it again. With notes kept in loam, it also adds a test note, moves the notes' folder aside before the restore, and checks that loam's start brought it back with the note; then it removes the moved folder (the versions earlier restores kept go into the restored one) and the test note. You should see `OK: restored … and 1 attachments`, `The test attachment … is back, matching its sha256.`, `The notes are back, the test note with them` when there are notes, then what to check in the browser, then `OK: restore drill done`. If you answer no at the question, the drill puts the test file and the notes' folder back itself; a drill that was killed puts the folder back the next time it runs.

Then:
1. Log in and check your goals, tags, comments, notes and attachments are there.
2. If anything is missing, put the replaced data back: `scripts/restore.sh --undo`.
3. Once you're happy, delete the kept copy: `scripts/restore.sh --cleanup`. It also deletes attachment files no data refers to any more, such as those added after the backup you restored; it lists them and asks first.

To restore an older day for real, run `scripts/restore.sh` and pick the day from the list. Everything written since that backup is replaced (and kept, so `--undo` works the same way). Notes kept in loam go back to that day too, as loam starts again: the version they were at stays in their repository, and `--undo` brings it back. A backup with no notes in it (`scripts/deploy.sh`'s `before-<rev>` copy) leaves them as they are. A backup whose notes are damaged is refused, with nothing changed. If the notes' folder in loam wasn't a whole notes base (missing, damaged, or not loam's), the backup's takes its place and the old one is kept whole beside it as `/data/vaults/<id>-before-restore-<time>`; the restore names it. It may hold notes newer than the backup, and nothing reads it any more. `scripts/restore.sh --cleanup` lists it as the notes folder as it was when a restore replaced it, with the command that copies it out of loam to look inside first, and deletes it only once you say yes. If loam then won't start, saying the notes in the backup couldn't be put back, it has removed none: free some disk space and start it again (`scripts/up.sh`), or restore another backup. Attachments added since stay in loam, unused, until `--cleanup`.

### B6. Move a host from titan's names to loam's (once)
**When:** a host that ran loam before the rename, when it was called titan (its container `titan`, its database `titan.db`, its secrets `TITAN_…` in Infisical's `/Titan` or `.env`). `scripts/deploy.sh` and `scripts/up.sh` refuse on it: this moves the host, then deploys. In the checkout, on `main`:
```bash
git pull --ff-only
scripts/rename-to-loam.sh
```
It pulls, then checks everything before it changes anything: no agent run in progress; the TOTP key there, as `TITAN_TOTP_KEY` (or `LOAM_TOTP_KEY`) in Infisical's `/Titan` or in `.env`, since loam doesn't start without it; Infisical readable and every folder listed; no secret that would land on another value; `compose.override.yml` readable by compose once renamed, and not pinning loam's volume elsewhere; room on Docker's disk for a copy. It then names the lines of `compose.override.yml` it will rename and asks once (`--yes` answers it).

Then, while titan keeps running, it:
1. backs up the database to `~/loam-backups/loam-<date>-<time>-before-rename.db`, checked (from inside titan's container while it runs; once stopped, from its volume). If titan is stopped and the backup says `unable to open database file`, `titan.db` has a `-wal` without its `-shm` (titan was killed): `docker start titan` once, which recovers it, then run the script again;
2. copies Infisical's `/Titan`, `/Titan/integrations` and `/Titan/agents` into `/loam`, `/loam/integrations` and `/loam/agents`, the `TITAN_` names as `LOAM_`, the others as they are; `/Titan` stays as it was. In `.env` it renames them (the file before kept as `.env.before-loam`). Where agents keep memories in Honcho, it sets `LOAM_HONCHO_WORKSPACE` to `titan`, the workspace they're in;
3. checks that loam's Infisical identity (D1) reads `/loam/integrations`. Its role from D1 step 4 names `/Titan/integrations` only: if so, it stops here and says what to change in **Access Control → Roles → loam-integrations-read** (Secrets Read on `/loam/integrations` too); then run it again;
4. renames the old names in `compose.override.yml` that compose.yml and the scripts gave (the service, its container and image, the volume, Traefik's router and middleware names, `TITAN_` variables, Titan in comments), the file before kept as `compose.override.yml.before-loam`; a path, a host name or a network's name with titan in it stays, and it lists those lines;
5. builds loam's image and starts it on a copy of the backup, and checks that loam keeps titan's networks and timezone.

A failure up to here leaves titan running as it was: fix what it says, and run it again. Only then does it stop the old containers (kept, stopped, with their networks), copy the old volume into loam's (every file checked, `titan.db` becoming `loam.db`; the old volume is only read), deploy, set up the runner side and the orchestrator again if they ran, check loam runs on the new volume, and write `.moved-to-loam`, its mark that the move finished. Its deploy doesn't pull again, so nothing needs GitHub while loam is down. A failure after the stop prints the one command back to titan. Run again after such a failure, it finds titan stopped and skips, saying so, the checks it makes on titan's container (the Infisical identity of step 3, the networks and timezone of step 5): an identity problem then shows only after the deploy, and the failure prints the way back. You should see:
```text
Moved <project>_titan_data to <project>_loam_data on <date>, with the backup …
Back to titan (what loam saved since is lost; Infisical's /Titan is as it was): docker rm -f loam … && rm -f …/.moved-to-loam && docker start titan …
Remove what's left of titan, once you're sure: docker rm -f titan …; docker network rm titan-…; docker volume rm <project>_titan_data; docker image rm titan:…; rm -f …/.env.before-loam …/compose.override.yml.before-loam
OK: loam runs as loam, on <project>_loam_data; …
```
with this host's names and paths in its lines. `.moved-to-loam` keeps them, so in the checkout these run them as they are:
```bash
bash -c "$(sed -n 's/^Back to titan[^:]*: //p' .moved-to-loam)"
```
goes back to titan, and once loam runs well (two weeks, say),
```bash
bash -c "$(sed -n 's/^Remove what.s left of titan[^:]*: //p' .moved-to-loam)"
```
removes what's left of titan. The way back removes loam's containers, starts titan's again on the old volume, and leaves Infisical as it was; what loam saved since the move is lost (it stays in loam's volume, and a later run of this script keeps a copy of it before it moves again). After the cleanup, the `/Titan` folders in Infisical are yours to delete in its web UI, and `~/titan-backups` too.

Everyone signs in again (the session cookie has a new name). Tokens issued before keep working. An agent you run elsewhere from an export reads `LOAM_TOKEN` now: export it again. A shell of yours that exports `TITAN_…` names: rename them (the script warns of them). [ADR 0068](adr/0068-the-rename-to-loam-and-what-keeps-the-old-name.md) says why.

---

## C. API tokens

**When:** whenever you build an agent, or a script of yours that talks to loam.

### C1. Create an agent and its token
loam → **Settings → Agents → New agent**:
- **Name:** anything; it shows as the author of whatever the agent writes (e.g. `assistant`, `capture`). You can rename it later; everything it wrote then shows the new name. The steps below call your chief of staff, the agent that talks to you, `assistant`; pick yours once in **Settings → Agents → Chief of staff** ([ADR 0039](adr/0039-chief-of-staff-as-configuration.md)).
- **What should it help with?** Tick its jobs, check what they need, and the preview of what it will be able to do. With no job ticked it sees only the goals you give it, and reports back on them.
- For other access (read only: e.g. a briefing that summarises your week; write only: e.g. a capture bot that only adds goals), set **Read** and **Write** on its **Access** tab.
- Description, runtime, model and soul are optional for now.

**Create**, then on the agent's page **API tokens → Issue token**. The token is shown **once**. Copy it straight into C2.

### C2. Store it
```bash
scripts/token-store.sh
```
It asks for the token's name (as in C1) and the token itself (not shown, so it stays out of your shell history), checks it looks like a loam token, and stores it as `LOAM_TOKEN_<NAME>` in `/loam/agents` (for `assistant`: `LOAM_TOKEN_ASSISTANT`), creating the folder the first time. Then it runs C3.

### C3. Test it
```bash
scripts/token-test.sh
```
It asks for the name and calls `/api/v1/me` with that token. You should see `OK: LOAM_TOKEN_ASSISTANT works: {"id":3,"principal":"assistant","scopes":["read","write"]}`.

API reference for building agents: [API.md](API.md), and `GET /api/v1/openapi.json` with a token.

---

## D. A calendar link (read-only)

**When:** for a calendar that publishes an ICS link, such as Outlook's below. Optional. **Without a terminal:** Settings → Setup, "Your calendar", takes the link in the browser, checks it, and keeps it in loam's own store, for one 6-digit code (ADR 0062). The steps below keep it in Infisical or `.env` instead.

### D1. A read-only identity for loam (only with Infisical)
Skip this step if your secrets are in `.env`: loam reads them from its own environment, which holds all of `.env` (`compose.yml` hands it over).

With Infisical, `infisical run --path=/loam` gives loam only `/loam`, not the `integrations` folder, so loam reads that folder itself, with an identity of its own. In your Infisical's web UI, open the project that holds `/loam`:
1. *(the script does this step)*
2. Left sidebar **Access Control** → tab **Machine Identities** → **Create identity**. Name it `loam`; pick the role **Viewer** for now. Universal Auth is on by default.
3. On the identity's page, under **Authentication** → **Add Client Secret** (TTL `0`, max uses `0`). Keep the **Client ID** and the **Client Secret** on screen; the secret is shown once.
4. Least privilege: **Access Control → Roles → Add role** `loam-integrations-read`: Secrets **Read** only, with a condition *environment = prod* and *secret path = `/loam/integrations`*. Then in **Machine Identities** edit `loam` and switch its role from Viewer to this one. (Viewer would let loam read `/loam/agents` too.)

Then, on loam's host:
```bash
scripts/infisical-identity.sh
```
It creates the folder `/loam/integrations` (step 1), asks for the Client ID and Client Secret and stores them in `/loam` with the project id from `.infisical.yaml` or `.infisical.json` (step 5), and finds the Infisical container on a Docker network loam is on, so loam can reach it (step 6; it stores `INFISICAL_URL` only if the container isn't called `infisical`). You should see `OK: loam's Infisical identity is stored`. If it says there's no Infisical container on a network loam is on, it names loam's: add one of them to Infisical's compose file, or Infisical's network to loam in `compose.override.yml`.

### D2. Get a fresh Outlook link (recommended)
If the link was ever shared (pasted in a chat, say), reset it first:
1. Outlook on the web → **Settings → Calendar → Shared calendars → Publish a calendar**.
2. For the calendar loam should show, choose **Reset links**, keeping the permission at **Can view all details**.
3. Copy the new **ICS** link (not the HTML one).

### D3. Store the link
```bash
scripts/outlook-link.sh
```
Paste the link when asked (it isn't shown). It refuses anything that isn't an `https://….ics` link, and stores it as `OUTLOOK_ICS_URL` in `/loam/integrations`. You should see `OK: OUTLOOK_ICS_URL stored`. For a second calendar, give it a name: `scripts/outlook-link.sh team` stores `OUTLOOK_TEAM_ICS_URL`.

### D4. Restart and connect
```bash
scripts/up.sh
```
loam restarts with the new secret (and the identity from D1). You should see `OK: loam is up at https://loam.example.com` (your address).

Then loam → **Settings → Sources → Add**:
- kind **ICS subscription**, name `Work (Outlook)`
- permission **Read** (the only choice for ICS)
- default tags `#work`
- secret reference for url: `OUTLOOK_ICS_URL` (the name, never the link)
- **Create**

On the integration's page, follow the three steps it shows:
1. **Test** → expect "✓ secret found" next to the reference ("via Infisical" under the buttons with D1's identity, "via the environment" with `.env`)
2. **Discover** → the calendar appears under **Calendars**, shown, with `#work` as its tags
3. **Enable** → the first sync starts at once; within a few seconds the header reads "OK · last synced just now · N events", and the **Sync log** has its first row

Every row of the log has the time, what triggered it, the outcome, the counts and a message; **details** expands the per-calendar results and any warnings (an unknown timezone, for instance, makes the run a *warning*, never a failure). **Sync now** runs it again immediately. A red row or a red dot on the Settings entry means it needs you: the message says what, and **Acknowledge** clears the badge.

### D5. Verify
```bash
scripts/integration-check.sh
```
It lists your integrations and checks the only one, or asks which. It fetches the feed once and prints counts only: `events`, `series`, `exdates`, `overrides`, `all_day`, `timezones`, `instances_in_window`. Compare them with what the calendar holds; the Windows timezone names should be listed under `timezones` and none under `unknown_timezones`.

Then in the app:
- **Day column:** the **Schedule** block lists today's meetings in order, with timed goals between them. Click one for its details; **Make a goal from this event** adds a day goal with its time and `#work`.
- **Week column:** the Mon–Sun strip shows a bar per day; click a day to jump the Day column there.
- **Filter:** press `1` (`#work`) and `2` (`#personal`): the meetings follow `#work` and disappear under `#personal`. `0` shows everything again.
- **Daylight saving:** move the Day column to a weekly meeting on both sides of a daylight-saving change; it keeps its local time.

✅ **Done when:** the integration shows a green dot, and filtering by `#personal` hides your work meetings.

---

## E. A read/write calendar (CalDAV)

**When:** for a CalDAV calendar of yours (iCloud and Fastmail below). Optional. **Without a terminal:** Settings → Setup, "Your calendar", connects the account in the browser, checked first, for one 6-digit code, read only unless you tick "Let loam add events too" (ADR 0062).

### E1. Pick a calendar and create a test calendar
Use an iCloud or Fastmail account. Create a new calendar named **loam test** first, so experiments stay out of your real calendar.

### E2. Create an app password
- **iCloud:** https://account.apple.com → **Sign-In and Security → App-Specific Passwords** → generate one named `loam`. Server `https://caldav.icloud.com`; username is your Apple ID email.
- **Fastmail:** **Settings → Privacy & Security → App passwords** → new password with **Calendars (CalDAV)** access. Server `https://caldav.fastmail.com/dav/`; username is your Fastmail address.

### E3. Store and connect
```bash
scripts/caldav-login.sh
```
It asks for the username (an email address) and the app password (not shown), and stores them as `CALDAV_USERNAME` / `CALDAV_PASSWORD` in `/loam/integrations`. You should see `OK: CalDAV login stored`. With `.env`, run `scripts/up.sh` next, so loam reads them.

Then loam → **Settings → Sources → Add**:
- kind **CalDAV**, **Server** from E2 (loam finds your calendars from there)
- secret references `CALDAV_USERNAME` / `CALDAV_PASSWORD`
- permission **read_write**
- default tag `#personal`

**Test** (both secrets ✓), **Discover**, make only **loam test** visible, tick it under **Time-blocks**, and **Enable**.

### E4. Verify
1. Day focus (`f`) → **New event**; it appears on your phone within a minute.
2. Edit it on your phone; loam shows the change after the next sync (Sync now to skip the wait).
3. Open the event in loam, edit it on your phone, then save in loam. You get "This event changed in your calendar" with your values kept and **Re-apply**.
4. Give a day goal a time and press `b` (or **Block in loam test** in its menu); a block appears in loam test. Drag the goal to another time in Day focus: the block moves too.
5. For an agent that should time-block: in **Settings → Agents**, open the agent, tick **Calendar events** on its **Access** tab and **Save**.

When happy, make your real calendar visible too.

### E5. Good to know
- **http** is accepted only for a server on your own network (a private or Tailscale address, a `.local`/`.lan` name). Anything else needs https.
- loam sends the password only to the server's own site (iCloud moves you to `pNN-caldav.icloud.com`, which is fine) and never from https down to http.
- A server that sends no ETags makes every edit from loam a conflict, on purpose: without them loam can't tell whether the event changed since it last looked.
- Notes longer than 2,000 characters are kept short in loam and are read-only in its edit form; change them in the calendar app.

### E6. Ask an agent from your calendar
`@assistant prepare meeting notes` in an event's title or description reaches the assistant's inbox, and the assistant writes the notes into a goal next to the meeting. It works whenever you write it in loam (Day focus → **New event**, or editing an event there). For what you write on your phone or computer too, mark the calendar as yours alone: **Settings → Sources →** the source **→ Calendars**, tick **Only I write** for a calendar nobody else writes to (a switch of its own, not a level). Even there, invites and meetings with guests are ignored (they carry other people's text, and invites land in your own calendar), and so is an event an agent last wrote. Leave it unticked for shared and work calendars. It counts from the next change of an event, not for what's already there.

---

## G. Shared calendars

**When:** whenever you want your goals in a calendar app. Nothing to set up first: no secret, no integration.

### G1. Make one and subscribe yourself
loam → **Settings → Shared calendars → New shared calendar**: name it, pick `#work`, keep **Day** and **Titles**, **Create link**. Then subscribe with the link:
- **Google Calendar** (web): **Other calendars → + → From URL**, paste, **Add calendar**.
- **iPhone:** open the link's **open it in Calendar**, or **Settings → Calendar → Accounts → Add Account → Other → Add Subscribed Calendar**.

### G2. Verify
1. Today's `#work` day goals appear at their times (Apple within minutes; Google can take up to a day the first time and after each change).
2. Switch the feed to **Busy only**: after the next refresh only "Busy" blocks remain.
3. **Rotate**: the old subscription stops updating (it keeps its last copy).

### G3. If Google never shows it
Behind Cloudflare, its **Bot Fight Mode** or **Browser Integrity Check** can challenge Google's fetcher, and the subscription then stays empty with no error. In Cloudflare → **Security → WAF → Custom rules**, add a rule: *URI Path starts with `/feeds/`* → **Skip** (Bot Fight Mode, Browser Integrity Check). Then remove and re-add the subscription in Google.

### G4. Logs
loam runs uvicorn with `--no-access-log`, so feed links never reach the container log. If your reverse proxy keeps an access log, it records request paths, feed links included: keep it off for loam, or keep that log private.

---

## H. Agent runs

**When:** only for agents; the rest of loam works without them. loam decides when an agent runs; its orchestrator starts it in a locked-down runner container, which runs the agent once in Claude Code with a Claude subscription, or in OpenCode or Codex CLI with a ChatGPT subscription: either subscription is enough. Claude Code, OpenCode and Codex are the runtimes; H4 builds the runner with the ones you pick. Do H1–H4, then H14, then H7, once each; H9–H10 for OpenCode or Codex agents. INSTALL.md, "Agents (optional)", says what this adds.

### H1. The orchestrator token
```bash
scripts/orchestrator-token.sh
```
loam issues the token and the script stores it as `LOAM_ORCHESTRATOR_TOKEN` in `/loam/agents` without showing it, then checks it can list due runs. You should see `OK: LOAM_ORCHESTRATOR_TOKEN is stored in /loam/agents and lists due runs; scripts/orchestrator-switch.sh starts the orchestrator with it (docs/OPERATIONS.md H14)` (after H14: `…; the orchestrator runs with it`: a new token restarts the orchestrator with it). Run again, it keeps a token that works and says `nothing changed` (after H14: `… works, and the orchestrator runs with it; nothing else changed`: it starts the orchestrator with the stored token, so one you replaced by hand reaches it too). It shows up in **Settings → Agents → Orchestrator**, where you can rotate or revoke it.

### H2. Your Claude subscription token
On a computer with Claude Code installed, in a terminal:
1. Run `claude setup-token`.
2. It opens the browser: log in to your Claude account and approve.
3. It prints a long-lived token starting `sk-ant-oat01-`. Keep the terminal open.

Then on loam's host:
```bash
scripts/claude-token.sh
```
Paste the token when asked (it isn't shown). It stores it as `CLAUDE_CODE_OAUTH_TOKEN` in `/loam/integrations`, where loam reads secrets, and reads it back. You should see `OK: CLAUDE_CODE_OAUTH_TOKEN is stored in /loam/integrations; loam hands it to each run`. Then close the other terminal. loam gives the token to each run, for that run only; it's never shown in loam. Runs count against your plan's usage limits.

**Settings → Agents → Providers** (and, once the runner is built and the orchestrator runs, H4 and H14, **Settings → Setup → Agents**) says whether loam finds the token (in `/loam/integrations`, `.env` or loam's own store, in the order a run looks) and, when loam's own store keeps it, about when it expires: a year after it was saved. Its Claude card shows the command above, and **Check again**. No field there takes the token: Anthropic's terms don't let apps like loam take your Claude sign-in ([ADR 0071](adr/0071-providers-what-agents-run-on-connected-from-settings.md)).

**Or an Anthropic API key, from a browser:** without a Claude subscription, Claude Code runs on an Anthropic API key, billed per use. Anthropic caps spending per workspace, not per key: in the Claude Console (console.anthropic.com), make the key in a workspace you keep for loam (not the default workspace, whose limit may not stop all usage), and set that workspace's monthly spend limit under **Spend limits** (it's the cap on what your agents spend; an agent's cost per run stays optional). Then in **Settings → Agents → Providers** use **Add a provider → Anthropic API key**: loam checks the key with Anthropic, asks for the 6-digit code, and keeps it as `ANTHROPIC_API_KEY` in its own store (or set that name in `/loam/integrations` or `.env`, which wins). An agent runs on it once its **Profile**'s **Runs on** says so; its runs get the key and never your Claude token ([ADR 0071](adr/0071-providers-what-agents-run-on-connected-from-settings.md)). **Remove** forgets loam's copy only: delete the key at console.anthropic.com to revoke it.

### H3. Do one run by hand
In **Settings → Agents**, open the agent (Claude Code), give it a soul (**Profile**), and tick the **Built-in tools** it may use (**Access**; none by default). Then:
```bash
scripts/agent-run-once.sh assistant
```
It presses **Run now** (the orchestrator may start only agents that are due), then does the orchestrator's job once: starts the run, prints the run's bundle (soul, model, permissions, the Claude Code command line, and the name of its one secret, not its value), ends the run, and checks the run token stopped working. Claude isn't started. You should see `OK: run 1 of assistant: started, bundle fetched, ended, and its run token no longer works`, and the run under **Runs** on the agent's page.

### H4. Build the runner and its networks
```bash
scripts/runner-setup.sh --runtimes claude-code,opencode
```
`--runtimes` names the runtimes the runner gets, separated by commas: `claude-code` for Claude Code agents (H2), `opencode` for OpenCode agents and `codex` for Codex agents (both H9), or several, as above. At least one. Each is downloaded from npm on this host, at the version `runner/Dockerfile` pins, under its maker's licence (Codex: Apache-2.0); loam never ships any. Without `--runtimes`, it keeps the ones the runner has (Claude Code and OpenCode, on a host that has none yet: Codex only when you name it), so H8 rebuilds what you picked. To add one later, run it again with all you want, e.g. `scripts/runner-setup.sh --runtimes claude-code,codex,opencode`.

It builds the runner image `loam-agent-runner:local` (the runtimes you picked, and the HTTP client agents allowed **Shell** use to reach loam's API during a run), and starts what `compose.yml` defines for it (the profile `runners`): one internal network per runtime with its own egress proxy, `loam-runners` with `loam-egress` (lets Claude Code runners reach `api.anthropic.com` and nothing else) `loam-runners-openai` with `loam-egress-openai` (lets OpenCode and Codex runners on your ChatGPT subscription reach `chatgpt.com` and nothing else), and `loam-runners-openrouter` with `loam-egress-openrouter` (lets OpenCode runners on an OpenRouter key reach `openrouter.ai` and nothing else, H11); loam joins all three, which restarts it once. And the Docker socket proxy `loam-docker-proxy` (on the internal network `loam-docker`, for the orchestrator). Every network and egress proxy starts whichever runtimes you picked: loam is on all of them either way, as compose can't leave a network out by profile, and an idle proxy serves no runner ([ADR 0045](adr/0045-runner-runtimes-chosen-at-build-time.md)). loam learns which runtimes the runner has, and refuses to run an agent on any other: Run now, a chat message and the orchestrator get the reason and the `scripts/runner-setup.sh --runtimes …` command that adds its runtime, and **Settings → Agents** marks the agent. Then it checks them, for each runtime you picked. You should see `loam knows the runner has claude-code, opencode.`, `api.anthropic.com through the egress proxy on loam-runners → 404`, `chatgpt.com through the egress proxy on loam-runners-openai → 403` (Cloudflare's answer: it got there), with OpenCode `openrouter.ai through the egress proxy on loam-runners-openrouter → …` (any answer but `000` means it got there), `socket proxy: /_ping → OK, /images/json → 403` and `OK: the runners are set up: …`. From then on, `scripts/up.sh`, `make deploy` and `scripts/rollback.sh` start the egress proxies and the socket proxy with loam; on a host that never ran H4 they start loam alone. Their containers are what tells the scripts this host runs agents, so after a `docker compose down` (which removes them, and the orchestrator's) run `scripts/runner-setup.sh && scripts/orchestrator-switch.sh`; leave out the second if the orchestrator was off.

⚠️ The socket proxy lets the orchestrator create containers, and **whoever can create containers can take over this host**: the proxy narrows Docker's API, it isn't a security boundary ([ADR 0004](adr/0004-agent-runner-isolation.md)). Only the orchestrator joins its network, never loam; `scripts/orchestrator-switch.sh` checks loam isn't on it.

### H7. Check a run end to end
```bash
scripts/runner-check.sh
```
First it proves the runner network is shut: from a container on `loam-runners`, `example.com` and every other provider's host (`chatgpt.com`, `openrouter.ai`: `runner/egress-*.hosts`) through the egress proxy are refused, `1.1.1.1` is unreachable, and outside names don't resolve. Then it runs a shell in the runner image itself, with the orchestrator's container settings, as an agent allowed Shell would have one: it must reach loam and `api.anthropic.com` and nothing else, and find nothing that looks like a credential in its environment or files (`loam and api.anthropic.com → reached; …` and `No credential in its environment or its files, and no managed Claude Code settings.`: an `/etc/claude-code` folder in the image would hand every run its settings, skills and hooks), and it must have `python3` for skills' scripts (`Python 3.11.2, for skills' scripts.`). It checks every attachment and every skill file in loam matches its sha256 (a damaged attachment is never handed to an agent; `scripts/restore.sh --attachments` puts it back).

Then it creates (or resets) the harmless agent **runner-check** (only the **Read** and **Shell** tools, model `haiku`) with a test task: a goal assigned to it with a small text file holding a fresh code word. Its agent also has one skill, loam's own `loam-check` fixture, whose word ends the answer, and whose script it runs with Shell: the script prints a hash of the code word and that `example.com` refused it. The check presses Run now and starts the runner exactly as the orchestrator does, with the orchestrator's own container settings, on the network of the host loam routes the run to (`Run … started; loam routes it to api.anthropic.com.`): it stops if that isn't the provider's. It waits for the run to end and checks Claude answered with the code word and runner-check's id, which proves the runner handed over the task with its file and Claude Code called loam's `me` tool over `/mcp` (the only place the id comes from). You should see `OK: run 2 of runner-check ended ok: Claude answered "loam-… 5 … example.com refused quokka", the code word in its task's file, its id from loam's me tool over /mcp, the word its skill loam-check adds (Skill(loam-check)) and the line its script prints (… example.com refused), with your subscription, …`, and the run under **Runs** on runner-check's page, with `Skills: loam-check v1 (used)`. The test task is deleted at the end. If the orchestrator catches the Run now first, the script says so and waits for that run instead, which proves its side too. It costs a few tokens of your plan; **runner-check** stays, and runs only when this script presses Run now.

A failure says which part didn't hold: one naming the word means the runner didn't hand over the skill or the runtime didn't load it; one naming the hash means the agent didn't run the script (its Shell, or the image's `python3`); one saying the script reached example.com means a run's network isn't shut (`runner/squid.conf`); one saying it couldn't reach the egress proxy at all means the check proved nothing (the failure names the proxy whose log to look at).

On an Anthropic API key instead of the subscription (H2):
```bash
scripts/runner-check.sh --provider anthropic
```
The same check, on `loam-runners`, with the harmless agent **runner-check-anthropic** (Claude Code on the key, `haiku`; Read and Shell). It needs no Claude token, and its run gets the key and never your token. You should see `OK: run … of the claude-code on anthropic check agent ended ok: …, with your anthropic key, not your subscription, …`. It costs a few cents against the key's workspace spend limit at most. Without a key loam can read, the run ends failed, saying where to connect it.

### H8. After an update that changed the runner
**When:** the deploy's list of commits (§Deploy) changed something under `runner/`. Rebuild the runner image, with the runtimes it has, and check it:
```bash
scripts/runner-setup.sh
scripts/runner-check.sh
scripts/runner-check.sh --runtime opencode
scripts/runner-check.sh --runtime codex
scripts/runner-check.sh --provider anthropic
scripts/runner-check.sh --provider openrouter
```
Leave out the second line if the runner has no Claude Code or you have no Claude subscription token (H2), and the ones for OpenCode or Codex if it has neither (H4): `runner-check.sh` stops at a runtime the runner doesn't have, naming the command that adds it. Claude Code on an Anthropic API key (H2) is the `--provider anthropic` line: leave it out without one. Leave out the last without an OpenRouter key (H11).

### H9. Your ChatGPT subscription, for OpenCode and Codex agents
OpenCode and Codex agents use OpenAI models through your ChatGPT plan, with the one login loam holds: a Codex run gets the same short-lived access token as an OpenCode run, as the file Codex reads its login from, and no refresh token ([ADR 0051](adr/0051-codex-cli-as-a-runtime.md)). Its sign-in can't be pasted in once like Claude's: every refresh replaces the token, so loam keeps the login itself, encrypted in its own database, and refreshes it. Nothing is stored in `.env` or Infisical.

From a browser: in **Settings → Agents → Providers**, the ChatGPT card's **Connect** ([ADR 0071](adr/0071-providers-what-agents-run-on-connected-from-settings.md)). It says the setting to turn on first (below), asks for the 6-digit code your authenticator shows (signing in decides whose account your agents' work goes to), and shows a code to type at `auth.openai.com`, in any browser, within 15 minutes; the page goes on by itself. The login loam had keeps working until the new one is saved. **Check now** asks your account for its models; **Remove** signs loam out, with the code. Each sign-in and removal is audited by name, as Settings → Secrets' changes are.

Or on loam's host:
1. In ChatGPT (web): **Settings → Security**, turn on **device code sign-in** for Codex, if it's there and off.
2. On loam's host:
```bash
scripts/openai-login.sh
```
It prints an address and a code. Open the address in any browser, sign in to ChatGPT and enter the code. You should see `OK: loam holds your ChatGPT login, refreshes it …`. Don't sign in with this login anywhere else: an OpenCode or Codex of yours elsewhere has its own. Runs count against your plan's usage limits.

### H10. Check an OpenCode or Codex run end to end
```bash
scripts/runner-check.sh --runtime opencode
```
As H7, on `loam-runners-openai`, with the harmless agent **runner-check-opencode** (Read and Shell). First loam asks your ChatGPT account which models it offers: that depends on your plan and on OpenAI's rollouts and retirements, so loam names none of its own. The check agent runs on the first of them that OpenCode in the runner knows; the script prints them and the one it picked. It also proves `api.anthropic.com` and `openrouter.ai` are refused there, as H7 proves `chatgpt.com` and `openrouter.ai` are refused on `loam-runners`. You should see `OK: run … of the opencode check agent ended ok: OpenCode answered "loam-… 6 … example.com refused quokka", the code word in its task's file, its id from loam's me tool over /mcp, the word its skill loam-check adds (skill(loam-check)) and the line its script prints (…), …`. If the run fails with "… is not supported when using Codex with a ChatGPT account", the account lists that model but Codex won't serve it to OpenCode: the failure names the next model and the command that tries it.

Then, for an agent of your own: in **Settings → Agents**, set **Runtime** to OpenCode. **Model** becomes a list of the models your account offers that OpenCode in the runner can run, the first picked, as the check above picks it (an OpenCode agent must name one; loam refuses one OpenCode doesn't know). The model that passed the check above is the safe choice. To see which of them OpenCode in the runner doesn't know:
```bash
scripts/openai-models.sh
```

For Codex, on a runner built with it (H4):
```bash
scripts/runner-check.sh --runtime codex
```
The same check with **runner-check-codex** (Read and Shell), on `loam-runners-openai`, on the first model your account offers (Codex runs any of them: it's the client your account offers them to). Its login is the file `auth.json` in a folder of its own the runner makes for its config, never in the run's folder. You should see `OK: run … of the codex check agent ended ok: Codex answered "loam-… 7 … example.com refused quokka", the code word in its task's file, its id from loam's me tool over /mcp, the word its skill loam-check adds and the line its script prints (…), …`: Codex has no skill tool, so the word only the skill holds is the proof it read it. `--model` picks another of your account's models.

Then set an agent's **Runtime** to Codex: the agent page offers it only when the runner has it. Codex has a shell and a file-editing tool, not tools that only read, find or fetch: an agent that reads files (**Read**, **Find**, **Search files**) or has skills needs **Shell** too, **Web fetch** isn't possible, and **Edit** and **Write** go together (one tool in Codex). loam refuses what Codex could only give by giving more, rather than widening it; the page says why. Its runs report no cost and have no cost limit, as OpenCode's.

### H11. An OpenRouter key, for OpenCode agents
Models from many companies with one key, billed per use at OpenRouter, run in OpenCode ([ADR 0071](adr/0071-providers-what-agents-run-on-connected-from-settings.md)). At openrouter.ai/keys, make a key **with a credit limit**: it's the cap on what your agents spend on it, as loam doesn't enforce a cost per run on OpenCode. Not a management key: it can't run models, and loam refuses it. Then in **Settings → Agents → Providers** use **Add a provider → OpenRouter**: loam checks the key with OpenRouter from its own server, then asks for the 6-digit code, and keeps it encrypted as `OPENROUTER_API_KEY` (or set that name in `/loam/integrations` or `.env`, which loam uses first). The card says what's left of the credit limit as loam's last check said, and warns when the key has none. Pick it on an agent's Profile under **Runs on**, then a model from OpenRouter's list: only models that can use tools, which agents need to reach loam.

Its runs are on a network of their own, `loam-runners-openrouter`, whose egress proxy lets through `openrouter.ai` and nothing else: not `chatgpt.com`, which an OpenCode run on your ChatGPT subscription reaches on its own network, and which with Shell reads your ChatGPT history (H12). The network and its proxy came with the loam update that added OpenRouter (`compose.yml`); adding or replacing a key needs no restart. Check it end to end, on a runner built with OpenCode (H4):
```bash
scripts/runner-check.sh --provider openrouter
```
As H10, on `loam-runners-openrouter`, with the harmless agent **runner-check-openrouter** (OpenCode on the key; Read and Shell), on OpenRouter's newest Claude Haiku (`~anthropic/claude-haiku-latest`) unless `--model` names another of its list's ids. It proves `chatgpt.com` and `api.anthropic.com` are refused there, and that loam routes the run to `openrouter.ai`. You should see `OK: run … of the opencode on openrouter check agent ended ok: OpenCode answered "loam-… 8 … example.com refused quokka", …, from a runner that can reach only loam and openrouter.ai`. It costs a few cents of the key's credit at most. Without a key loam can read, the run ends failed, saying where to connect it.

### H12. Before an OpenCode or Codex agent gets Shell
```bash
scripts/openai-reach.sh
```
An OpenCode or Codex agent with **Shell** can read the ChatGPT access token its run gets (the same token for both), and send it to `chatgpt.com`. This checks what that token opens there besides Codex: it asks for your conversation history, your shared links and your account profile, GET only, and shows only "allowed" or "refused", never what came back. You should see `OK: the token is refused on your conversation history, shared links and profile …`. When this was written, it said all three are allowed ([ADR 0006](adr/0006-titan-holds-the-chatgpt-login.md)), so tick **Shell** for an OpenCode or Codex agent only if you'd trust it with your ChatGPT history; the agent page warns you when you do. Run it again after signing loam in to ChatGPT again (H9) or an OpenCode or Codex update.

### H14. Let loam's orchestrator start the runs
**When:** once, after H4; and again after `--stop` (§F). The orchestrator is loam's own: loam's image, the orchestrator token alone (H1's, nothing new to store), reaching only loam and the socket proxy, and listening on nothing. loam itself still has no Docker access.
```bash
scripts/orchestrator-switch.sh
```
It says what it does, checks loam still has no Docker socket and isn't on `loam-docker`, starts `loam-orchestrator`, and checks from inside it that loam takes its token and the socket proxy answers: `loam /api/v1/runs/due → 200; socket proxy /_ping → 200, /images/json → 403`. A token revoked in Settings → Agents stops it there, saying so: `scripts/orchestrator-token.sh --yes` replaces it (H1). Last, its log must say it waits for due runs, and hold no token. You should see `OK: the orchestrator starts the agent runs. …`. Then send a message in **Chat**: its reply should say **Working…** within 15 seconds. `scripts/deploy.sh` rebuilds and restarts the orchestrator with loam from now on.

From then on, an agent runs for a recurring task assigned to it, at each occurrence's time, and **Run now** on its page starts it within seconds. Its last three runs show under **Runs** with their status, cost and the agent's answer; **Run log** below them has all of them. **Runs per day**, on its **Access** tab, is how many runs it may have a day (1 to 1000).

To stop all runs at once, `scripts/orchestrator-switch.sh --stop` (§F).

---

## I. Email accounts

**When:** only for agents that read or send mail. Optional. loam reads mailboxes over IMAP and sends from them over SMTP for your agents, with the password in `/loam/integrations`, where no agent can read it. I1 once on the Docker host; I2–I5 for an agent's own mailbox (`assistant@` below); I7 for each of your own mailboxes an agent may read; I8 for an Outlook.com mailbox.

### I1. Prove the IMAP contract against a real Dovecot
```bash
scripts/imap-contract-check.sh
```
It starts a throwaway Dovecot (2.4.5, pinned by digest) on a private Docker network, fills a test folder with the test mails, and runs loam's own image against it over TLS and STARTTLS: discovery, a first sync, reading a message in full, a sync with nothing new, a new and an expunged message, and a recreated folder (a new UIDVALIDITY). Then it removes everything. You should see steps 1–7 twice and `OK: the IMAP contract holds against Dovecot 2.4.5, over TLS and STARTTLS`. It needs the image the scripts build (`scripts/up.sh` or `make deploy` first) and touches none of your mailboxes.

### I2. A password only loam holds
If the agent's mail password is anywhere else already (a skill's settings, another tool's credentials), give `assistant@` a new password at your mail host's web settings first, or an app password if the host offers them. Every copy of the old one stops working, including the ones you can't see from here. Keep the new one at hand for I3; don't write it anywhere else. Once I3 is done, delete the old login from any tool that held it, so it isn't refilled by mistake.

### I3. Store the login for loam only
```bash
scripts/mail-login.sh assistant
```
`assistant` is the mailbox's NAME. Renewing a login keeps the one its account's secret fields already use (`MAIL_<NAME>_USERNAME` and `MAIL_<NAME>_PASSWORD`, in Settings → Channels → the account): another NAME stores secrets no account reads. When the NAME isn't stored yet but other mailboxes' are, the script names those and says so; with `--yes` it refuses.

It asks for the login (usually `assistant@…`) and the password (not shown), and stores them as `MAIL_ASSISTANT_USERNAME` and `MAIL_ASSISTANT_PASSWORD` in `/loam/integrations`. With Infisical it then looks in `/loam/agents`, which an agent's runs can read: it removes `SMTP_PASS` and the other names an agent's own mail login had there (it asks first), and it stops with `FAILED: /loam/agents held this very password …` if any secret there still holds the new password, naming it, never showing it. You should see `OK: MAIL_ASSISTANT_USERNAME and MAIL_ASSISTANT_PASSWORD are stored in /loam/integrations, and no agent holds the password; continue with I4`. With `.env`, run `scripts/up.sh` next, so loam reads them.

### I4. Add assistant@ in loam
loam → **Settings → Channels → Add**:
- **Connector** `imap-smtp (email)`, **Name** `assistant@`, **Type** *An agent's own*, **Belongs to** the assistant (level *standard*: a new account is *restricted*, and changing it takes the 6-digit code)
- **Incoming mail**: your host's IMAP server, **TLS** on 993 (or STARTTLS on 143); **Secret: login** `MAIL_ASSISTANT_USERNAME`, **Secret: password** `MAIL_ASSISTANT_PASSWORD`
- **Outgoing mail**: its SMTP server, **TLS** on 465 (or STARTTLS on 587); **Sends as** the assistant's address; the same two secret names
- **Create**, then **Test**: you should see `IMAP ok, … folders · SMTP auth ok`. Then **Discover**, tick the folders the assistant should see under **Resources** (only the inbox is ticked), and **Switch on**.

The page says *read-only enforced by loam only*: the password opens everything at the host, and only loam keeps the assistant from changing anything there. To check from the terminal:
```bash
scripts/integration-check.sh
```
It lists the integrations and asks for the id (the number at the end of the account's page address), then prints the same lines as Test.

### I5. Grant it to the assistant
- **Settings → Agents → assistant → Access → Channels**: `assistant@`, level **Send**. Add the addresses it may write to without asking you to its allowlist on the same tab.
- **Settings → Channels → Your addresses**: add your own address on the `email` channel. Mail from it that passes DMARC is labelled *You*, and only that wakes the assistant.

Then check: send the assistant a mail mentioning `@assistant` from your own address. After the next sync (or **Sync now** on the account's page) it's listed there as *You*, and the assistant has an inbox item. In your mail client, `assistant@`'s inbox is still unread.

### I7. Your own mailboxes, for an agent to read
**Without a terminal:** Settings → Setup, "Your mail", connects one of your own mailboxes in the browser: its address, its server, the password (an app password where your provider has them), checked first, kept in loam's own store, for one 6-digit code (ADR 0062). It's one of yours, as below; grant it as below. The steps below keep the password in Infisical or `.env` instead.

For each, e.g. your personal one:
```bash
scripts/mail-login.sh owner
```
Then **Settings → Channels → Add** as in I4, with **Type** *Yours* (it starts *Restricted*, its level, and has no SMTP: nothing is ever sent from your accounts) and the secrets `MAIL_OWNER_USERNAME` / `MAIL_OWNER_PASSWORD`. Grant it with level **Read** on the agent's page, narrowed to the folders it needs. An agent that reads it can only send to you.

**Proof that mail is from you** (on the account page, optional): your receiving server's authserv-id, the first word of the `Authentication-Results` header it adds, but only if your host documents that it removes such headers arriving from outside (leave it empty when unsure: loam would trust a forged one if your server let it through and added none of its own); and its host names as they appear after `by` in the `Received` header where mail enters it, for SPF. Without them, loam checks DKIM itself, which is what most hosts sign with.

### I8. An Outlook.com mailbox (Microsoft sign-in)
Outlook.com (and Hotmail, Live) takes no passwords over IMAP and SMTP, only a Microsoft sign-in. loam signs in itself and keeps the login in its own database, encrypted; no password goes into `.env` or Infisical, and no agent ever holds the login. It needs an app registration of yours, once, for all such mailboxes ([ADR 0023](adr/0023-outlook-accounts-over-oauth2.md)).

**Once, in Microsoft's portals** (signed in with your personal Microsoft account):
1. **A directory for it.** A personal account can't register an app without one. Open https://entra.microsoft.com: if the upper right shows a directory name under your account, skip to step 2. If it shows only a GUID, sign up for an Azure free account at https://azure.microsoft.com/pricing/purchase-options/azure-account with the same account; that gives it a *Default Directory*. Nothing in it costs anything; loam uses no Azure service.
2. **The app.** In https://entra.microsoft.com → **Entra ID** → **App registrations** → **New registration**: name **loam**, **Supported account types** **Personal accounts only**, no redirect URI → **Register**. Copy the **Application (client) ID** from its Overview: it isn't a secret.
3. **Public client flows.** In the app → **Authentication** → **Advanced settings** → **Allow public client flows** → **Yes** → **Save**. No client secret, ever: leave *Certificates & secrets* empty.

**For each mailbox:**
1. **IMAP on.** In Outlook.com → **Settings** → **Mail** → **Forwarding and IMAP** → **Let devices and apps use IMAP** → on → **Save** (it's off by default).
2. **The account in loam.** loam → **Settings → Channels → Add**: **Connector** `imap-smtp (email)`, a **Name**, the **Type** (and **Belongs to**) as in I4 or I7, **Sign-in** *Microsoft (Outlook.com)*, its **Address**, the **Application (client) id** from step 2 above, and for one that isn't yours **Sends from it** ticked → **Create**. The servers are Microsoft's; there are no secrets to name.
3. **Sign loam in:**
```bash
scripts/outlook-mail-login.sh
```
It lists your Outlook.com accounts (with more than one, it asks for the id: the number at the end of the account's page address) and prints an address and a code: open https://microsoft.com/devicelogin in any browser, sign in as the mailbox's address, enter the code and allow loam. Within 15 minutes the script goes on by itself, checks IMAP and SMTP with the login, and ends with `ok: signed in as` the address`, IMAP ok, … folders`, `ok: SMTP auth ok` (for one of yours `ok: no SMTP: this account can only be read`) and `OK: Signed in as` the address`: loam holds account` its id`'s Microsoft login and refreshes it itself; IMAP and SMTP took it`. Then **Discover**, tick the folders and **Switch on** on the account's page, and grant it as in I5 or I7.

If it stops with `FAILED:`, the line above says what to fix: `Microsoft doesn't know the application (client) id` (copy it again from the app's Overview into the account page, **Save**), `the app registration doesn't allow public client flows` (step 3 above), `the app registration is for work or school accounts only` (register it again with **Personal accounts only**), `Outlook.com refused the login` (IMAP on, step 1; and sign in as the account's own address). Running it again is safe: it asks before replacing a login, and keeps every message.

**Good to know:** if the account shows **Needs attention** with `the Microsoft sign-in stopped working`, check that IMAP is still on in Outlook.com (step 1), then run `scripts/outlook-mail-login.sh` again. Changing the account's address or client id forgets its login: sign in again after. Microsoft ends a login you sign out of everywhere, or one unused for 90 days; one that starts sending (you ticked **Sends from it** later) needs a new sign-in too, to allow SMTP. Outlook.com's own sending limits apply on top of loam's hourly limit: for Microsoft 365 subscribers 5,000 recipients a day, 1,000 of them new to you, fewer for free accounts (Microsoft names no number).

---

## J. The Reader

The Reader's library is loam's own: documents come in by the Reader's mailbox (J5), Save (J6) and feeds (J7), and highlights by Kindle (J11) and Snipd (J12), each optional: set up the ones you use. Nothing in it is sent anywhere.

### J4. Check share links from outside
**When:** once loam is reachable from outside (B3). Your reverse proxy or tunnel must pass every path to loam, and the share page's headers as loam sends them:
```bash
scripts/check-live.sh
```
You should see `/s/… → 404 with the share page's headers` and `/s/share.css?v=… → that stylesheet`. If it says a cache (Cloudflare, say) serves another stylesheet, set its caching level back to **Standard** (Cloudflare → Caching → Configuration → **Caching Level**), so an update's new stylesheet isn't hidden behind the old one. Then in loam → Reader, open an article, **Share**, and open the link in a private window on your phone (mobile data): the article and your highlighted passages, without your notes and without logging in. **Settings → Reading → Shared links** shows it with 1 view; **Revoke** it, reload on the phone: "This link doesn’t work".

### J5. The Reader's mailbox
**When:** you want newsletters in the Reader. They reach it through a mailbox of its own, used for nothing else: each mail in it becomes a document in the Reader, and is then deleted from the mailbox. It's never a channel: no agent reads the mailbox, and nothing in it wakes one.

**Without a terminal:** after step 1, Settings → Setup, "The Reader's mailbox", connects it in the browser: its address, its server, the password (an app password where your provider has them), checked first, kept in loam's own store, for one 6-digit code (ADR 0062). Then step 4 as below. Steps 2 and 3 keep the password in Infisical or `.env` instead.

1. **The mailbox.** At your mail host, make a mailbox for this alone (an address nobody writes to, only newsletters), with IMAP on. Keep its password, or an app password for it, at hand. Nothing else may be in its folder: everything there is imported and deleted.
2. **Store its password:**
   ```bash
   scripts/reader-inbox.sh
   ```
   It asks for the password (not shown) and stores it as `READER_INBOX_PASSWORD` in `/loam/integrations`. You should see `OK: READER_INBOX_PASSWORD is stored in /loam/integrations. Next: loam → the Reader's settings, secret READER_INBOX_PASSWORD (docs/OPERATIONS.md J5)`. **With `.env`** it says `stored in .env` and asks you to run `scripts/up.sh` first: loam reads `.env` when it starts, so it sees the password only after
   ```bash
   scripts/up.sh
   ```
3. **Set it up.** loam → **the Reader's settings** (its ⋯): its IMAP **Server**, **Port** and **Security**, the **User** (usually its address), the **Folder** (`INBOX`), and the secret `READER_INBOX_PASSWORD` → **Set up**. **Test** says `Signed in as …: N mails in INBOX`.
4. **Confirm.** loam counts the mails first and touches nothing: it shows `N mails will be imported and deleted.` Check that the server, user and folder it names are the Reader's mailbox, then **Import and delete them**. Changing the server, user or folder later asks again.
5. **Check.** Send a newsletter to it (or subscribe one), then in the Reader press **Check mail**: it comes in (or at the next look, every 15 minutes), and the mail is gone from the mailbox. A mail that can't become a document stays there, listed under **Mails that stayed** with why.

### J6. Save a web page
Articles from the web reach the Reader by Save: the Reader's **Sources → Save a page**, a bookmarklet, or Android's Share. Nothing to store, no script.

1. **The bookmarklet.** loam → **Reader → Sources → Save a page**: drag **Save to loam** to your browser's bookmarks bar (in Safari, show the Favorites Bar first). Clicking it in loam only says "Drag it to your bookmarks bar".
2. **Check.** Open any article on the web and click **Save to loam**: loam opens in a new tab, at **Save a page** with the article's address filled in. Press **Save** (loam never saves by the link alone, [ADR 0028](adr/0028-save-a-web-page.md)): `Saved to your library`, and the article opens, its text only. Click it again on the same article: `Already in your library`. A page that needs a login or JavaScript is kept with its title and address, saying loam couldn't read its text; open it at its site.
3. **On your phone:** with loam installed as an app (Android, Chrome → ⋮ → **Add to Home screen** → **Install**), **Share** a page from Chrome or another app and pick **loam**: it opens at **Save a page** with the link filled in (after the login, if you're logged out); press **Save**. Without the app, paste an address into **Sources → Save a page** in the Reader.

### J7. Feeds
RSS and Atom feeds bring their new entries into the Reader's Inbox; when you add one, its latest 10. Nothing to store, no script.

1. **Your feeds from another reader.** Export your feed subscriptions there as OPML (most readers' feed settings have an **Export OPML**): you get a `.opml` file. loam → **Reader → Sources → Follow a feed** → **Import OPML**, pick the file: a toast says how many were added. Each is fetched in the next quarter of an hour, with its latest 10 entries.
2. **One more feed:** paste a feed's address, or just the site's, into **Follow a feed** → **Follow**. A site with several feeds asks which.
3. **Check.** Each feed in **Sources** shows how many documents it brought and when it was last fetched; one that isn't working says so. Open it: its pane says why, and has **Rename**, **Pause** (or **Resume**: one at an address loam doesn't fetch is tried again) and **Unfollow** (its documents stay). In the Inbox, a feed's documents carry its name, and **All documents** (beside Find) shows one feed's.
4. **Export OPML** (beside Import OPML) keeps a copy of your list.

### J11. The Kindle extension
**When:** you want your Kindle highlights in loam. From then on your new Kindle highlights come into loam by themselves: a browser extension reads Amazon's notebook (read.amazon.com/notebook) with your browser's own Amazon session, every 3 hours while the browser runs and whenever you open the notebook, and hands each page to loam as it is; loam reads it. It never sees your Amazon password, and its token can do nothing but push Kindle pages.

**Two machines.** The scripts run on **loam's host**, as everywhere in this guide: from your computer, in a terminal with an SSH session to loam's host if loam runs elsewhere. The browser is on your **computer** (Chrome or Arc), and the extension is loaded there, from a checkout of loam on that computer. If you use both browsers, do steps 1 and 2 in each.

**1. Connect it: one command (loam's host), one click and one paste (your computer).** On loam's host:
```bash
scripts/kindle-extension.sh
```
It adds Kindle to loam (Settings → Sources → Kindle) and prints:
- **one line**, `https://…/api/v1/integrations/N/push loampush_…`, shown this once;
- the **check command** for step 2, `ssh …@… … < ~/Downloads/loam-kindle-check.json && rm -i ~/Downloads/loam-kindle-check.json`, with the host's address as your SSH session reached it. Leave the terminal open.

On your computer, in Chrome or Arc: `chrome://extensions` → **Developer mode** on → **Load unpacked** → the folder `extension/kindle` of your loam checkout there (the script says how to clone one if it has none). Its **Options** open: under **1. Connect**, paste the line, pick your Kindle store (read.amazon.com, unless you buy your Kindle books from amazon.de, amazon.co.uk, …), **Save**, and allow the browser to reach your loam and the notebook. It says `loam at https://…, token loampush_…; Amazon at read.amazon.com.` Pin the extension (the puzzle piece → pin) to see its button. Nothing syncs yet.

If the script says `FAILED: loam isn't running here: run this where loam runs`, you ran it on your computer: run it in the SSH session to loam's host.

**2. The check, once, before the first sync.** It answers three questions: does a background fetch carry your Amazon session in this browser, does loam read your real notebook as its test pages (`tests/fixtures/kindle/`) expect, and are Kindle's location numbers the ones your Kindle highlights already in loam have (from an earlier import, if any). A sync takes those highlights over only where they are: elsewhere, it would bring them a second time. It compares with what loam has, and needs no other account.
1. On your computer, sign in at https://read.amazon.com/notebook (or your store's) and see your books there. Close that tab. If your Downloads has a `loam-kindle-check.json` from before, delete it.
2. Options → **2. Check**. It reads the library and each book's first page, pushes only the library (which stores nothing) and saves the pages as `loam-kindle-check.json` in your Downloads. It says how it read them:
   - `Read by a background fetch: …`: it syncs with no tab open;
   - `A background fetch was signed out, and no notebook tab is open: …`: open the notebook again, signed in, **leave it open**, and **Check** again. Then it says `Read from the notebook's tab: …`: it syncs while a notebook tab is open, and whenever you open one.
3. In a terminal **on your computer** (not the SSH session), run the check command step 1 printed. It sends the file to loam's host over SSH, where loam reads it as a push would, changing nothing, and prints how the pages were read, `The library: N books.`, a line per book (its title, ASIN, how many highlights, how they're placed), and for each book loam has already, `In loam: N at the same location, N the same passage where one has no location, N the same passage at another location, N new on Kindle.` It prints no passage. When the check found nothing, `rm -i` asks to delete the file: answer `y`. Otherwise answer `n`.

| It ends with | What it means | Do this |
|---|---|---|
| `OK: press Start syncing in the extension's Options` | loam reads your notebook as its test pages have it, and above it: `Kindle's locations are the ones loam has (N highlights at the same place)`, or `No book here is one loam has`. | Delete the file (`y`), then step 3. |
| `OK: loam reads your notebook, with a note above …` | `Differs from the fixtures: …` says how Amazon's page differs from the test pages, or `Your library takes at least N pages, more than the 200 one sync reads` says some books would never sync. It works otherwise. | Keep the file (`n`). Step 3. |
| `FAILED: a sync would bring those highlights twice …` | `Kindle's location 1207, loam's 1206`: Kindle numbers them otherwise than the import did. | **Don't start syncing.** Keep the file. |
| `FAILED: loam can't read your notebook …` | `Page N: loam can't read it: …` says why. | **Don't start syncing.** Keep the file. |
| `ssh: Could not resolve hostname …` or `Connection refused` | Your computer reaches loam's host by another address than the one printed. | Use the address your SSH session uses instead of the one after `ssh`, and run it again. |

**The file holds your highlights:** keep it in your Downloads, never in a repository or an issue. To report a problem, describe what the check printed; never attach the file.

**3. Start syncing.** Options → **3. Sync** → **Start syncing**. It syncs at once (`Synced N pages, read in the background.`), then every 3 hours and whenever you open the notebook. **Stop syncing** stops it, also in the middle of a sync. **Check it live:** highlight a passage on your Kindle, open https://read.amazon.com/notebook once it shows there: within a minute loam → Highlights → Books has it, with nothing done by hand, and Settings → Sources → Kindle's sync log says `“…”: 1 highlight added`.

The extension's button shows the last sync, and a `!` on it when something needs you:

| It says | Do this |
|---|---|
| `Syncs when you open the notebook: this browser's background fetch has no Amazon session.` (no `!`) | Nothing: in this browser it syncs through the notebook's tab, whenever you open it. |
| `Signed out of Amazon. Sign in at …` | Sign in at the notebook; opening it syncs. |
| `Couldn't read Amazon's notebook: …` | Amazon changed its page (loam's Kindle source needs attention too). Press Check and keep the file. |
| `Stopped at 200 pages, the most one sync reads: …` | Your library is larger than one sync reads, and the same books are left out each time. |
| `loam refused the token (…)` | Its token was revoked, or Kindle is switched off: run `scripts/kindle-extension.sh` again on loam's host, paste the new line under Connect, **Save**. |
| `Couldn't reach loam at …` | loam is down or unreachable from your computer; the next sync tries again. |

**Firefox**, until a signed build: `about:debugging` → **This Firefox** → **Load Temporary Add-on** → the folder's `manifest.json`; it's gone when Firefox restarts. **Another browser** is another run of step 1: each has its own token, listed in Settings → Sources → Kindle, where **Revoke** ends one.

### J12. Connect Snipd
**When:** you want your Snipd podcast snips in loam. On loam's host (over SSH is fine; use an interactive session or `ssh -t`) run:
```bash
scripts/snipd-login.sh
```
It adds the source **Snipd** (read only, every 30 minutes) if it isn't there and prints `Open https://app.snipd.com/obsidian/auth?uuid=… in a browser and sign in to Snipd within 10 minutes`. Copy the address it prints into a browser where you're signed in to app.snipd.com (it's a key to your snips until you've signed in: don't paste it anywhere else) and sign in there if it asks; Snipd calls it its Obsidian connection, which is the same API. The script goes on by itself, checks the sign-in and ends with `OK: Signed in: Snipd is source` and its id. **You should see** before it `ok: Signed in to Snipd: N episodes with N snips`.

**Check it:** loam → **Settings → Sources → Snipd**: the health dot is green, **Sign-in** says `Signed in …`, and within a minute the log shows a sync, `N added`. A first sync of many episodes takes a few runs, a minute apart. Then **Highlights → Documents**, choose **Podcasts** in the list's filter: each episode, tagged *Podcast*. Open one: its snips in time order, each with `▶ 12:34–13:10`, which opens that moment in Snipd, and under a note Snipd wrote `This note may be its source's AI's`. The Reader's Inbox doesn't list them. Make a snip in Snipd: it's there within 30 minutes, with nothing for you to do.

**When Snipd misbehaves:** Snipd's export API is undocumented ([ADR 0036](adr/0036-snipd-through-its-export-api.md)). To see what it answers, for an issue report:
```bash
scripts/snipd-check.sh --pairing
```
It prints Snipd's answers, counts and forms only, never what your snips say: `token: works, N days after the sign-in`, the listing's batches, `snip_created_time looks like: …; loam reads it: yes`, `episode_id is the UUID in the episode's share URL: yes`, what exporting an episode with no snips left answers. It then asks you to delete a snip in Snipd you don't need (type `skip` if you have none), and prints `a deletion moves the mark: yes` or `no`. Last, it signs in once more (the address again: open it and sign in), which replaces loam's token, and prints how long Snipd held each wait, what the address answers once used, and whether the token it replaced still works. It ends with `OK: Snipd's answers are above`. Leave out `--pairing` to skip the second sign-in.

| It ends with | What happened | Do this |
|---|---|---|
| `FAILED: … run it in a terminal` | It ran without a terminal (cron, a pipe). | Run it in a terminal. |
| `loam: you didn't sign in within 10 minutes; run it again` | The address wasn't opened, or Snipd's sign-in didn't finish. | Run it again: a new address. |
| `loam: Snipd refused the pairing (HTTP …)` | Snipd's sign-in changed or is down. | Wait an hour, run it again. |
| `FAILED: Snipd didn't take the sign-in (above)` | Snipd refused the new token. | Run it again. |

**Good to know:** if Snipd ends the sign-in, the source shows **Needs attention** with `Snipd refused loam's sign-in (HTTP 401): scripts/snipd-login.sh signs in again`: run it again. It replaces the token and keeps every snip. There is no need to delete the source to sign in again: deleting it stops the sync and keeps what it brought in your library. A note you edit in loam stays yours; a snip you delete in loam never comes back. A snip you delete in Snipd stays in loam, marked *Deleted on Snipd*, out of the daily review. If Snipd changes its API, the source shows **Needs attention** with `Snipd's export isn't in the form loam asked for…`, and nothing in loam changes.

### J13. Link old notes to your reading
**When:** once, after updating to a loam that records which Reader document a note was filed from. A note's Source line opens the article in the Reader only when loam has that record; notes the curator filed earlier from articles it read itself have none. Safe to run again later: it never records a link twice.
```bash
scripts/link-reading-sources.sh
```
It lists each note whose citation (a `sources` entry in its frontmatter, or an item of its `### Source` section) is the title of a document in your library, or starts with it ("On base rates, A. Writer, saved …"), numbered, with the document it would link: its title, author, site, when it was saved and whether it's in Archive. Titles that more than one document has are listed apart and never recorded: delete the duplicate in the Reader and run it again. Nothing is guessed: a title later in the line, or with other words after it, isn't listed. Then it asks once: `y` records them all, `n` (or nothing) none, or type the numbers to leave out, e.g. `3 7`. It changes no note. **You should see** `OK: recorded 12 links to your reading`, and that note's Source line opens the article. Run again with nothing new: `OK: nothing to record: …`. If it says `your notes or your library changed since the list: run it again`, do that: it recorded nothing. A vault that hasn't synced yet is skipped, with a line saying so.

---

## K. Daily briefing

**When:** you want a morning mail from your chief of staff. The briefing is a job of an agent's: a task "Daily briefing" at 07:00 every day starts its run, and it calls two of loam's tools. loam gathers your tasks, habit, quests and the newsletters in the Reader's library; the agent writes the judgment; loam renders the mail, sends it to you from the agent's mailbox, and keeps it on **Daily briefing**. Before K1: agent runs work (H), the agent's mailbox is in loam with its send grant (I4, I5), your own address is set on the email channel (**Settings → Channels**), and newsletters reach the Reader (J5).

### K1. Give the assistant the daily briefing
```bash
scripts/briefing-task.sh assistant
```
It says what it does and asks: the assistant gets the task "Daily briefing" every day at 07:00, from tomorrow, assigned to it, whose notes say what to do (call `briefing_inputs`, stop when there are no newsletters and no tasks, write the six fields, call `send_briefing`, mark the task done). Run again, it leaves a task it already has as it is: what it writes comes from the briefing's configuration (**the Daily briefing's settings**), not the task's notes. If it lacks **Read** or **Reading**, it turns them on (a new version of it; it then sends only to you). Anything still missing is a `Still to do:` line; do it and run the script again. You should see `OK: assistant sends your daily briefing every morning at 07:00; …`, and the task in your planner tomorrow, assigned to the assistant: move, pause or delete it as any other, or set it to repeat on weekdays only (the script, run again, leaves it so).

### K2. Send the first one
```bash
scripts/briefing-task.sh --run assistant
```
It gives the assistant today's briefing as a task now, which starts its run, and waits up to 10 minutes for the briefing it keeps. You should see `OK: the briefing for` today's date `went out; it's on Daily briefing in loam`, the mail in your inbox, and the briefing on **Daily briefing**. If it says it waits in your **Inbox** (its hourly limit), send it there. If there were no newsletters and no tasks today, it sends none: run it again tomorrow. Each `--run` adds one more task for today, ticked once it's done.

### K4. Send the briefing to your main address only
Until you pick one, the briefing goes to every one of your own email addresses.
```bash
scripts/main-address.sh owner@example.org
```
Use your own address in place of `owner@example.org`. It says what it does and asks. You should see `OK: owner@example.org is your main email address: the next briefing goes there only`, and **Main** next to it in **Settings → Channels → Your addresses** (where its **Main** button does the same; pressed again, none is). If it says it isn't one of your own addresses, it lists those: add it there, then run this again. Your other addresses stay yours: the assistant may still send to them, and mail from them is still from you.

---

## L. Agent memory

**When:** you want agents to remember. Optional: without a Honcho of yours, agents run without memory. With one, they keep their memories in it, in loam's own workspace, `loam` (or what `LOAM_HONCHO_WORKSPACE` names: a host from before the rename keeps `titan`, where its memories are), through loam; the key stays in `/loam/integrations`, where no agent can read it. [MEMORY.md](MEMORY.md) says what memory holds and how agents reach it.

### L1. Store the key
On the host where Honcho runs, with its API container named `honcho-api`:
```bash
scripts/honcho-token.sh
```
It makes a key for loam's workspace only (`loam`, or `LOAM_HONCHO_WORKSPACE`'s) inside `honcho-api`, from its own secret, and stores it as `HONCHO_API_KEY` in `/loam/integrations` without showing it. You should see `OK: HONCHO_API_KEY is stored in /loam/integrations`. With `.env`, run `scripts/up.sh` next, so loam reads it.

Then loam → **Settings → Sources → Add**: kind **Honcho (agent memory)**, name `Memory`, server `http://honcho-api:8000`, secret reference `HONCHO_API_KEY`. **Create**, **Test** (you should see `Honcho accepted the key; workspace loam is there`), **Discover**, **Enable**. loam reaches `honcho-api` over a Docker network they share: put that network in `compose.override.yml` (INSTALL.md, "Behind your own reverse proxy", shows the form).

### L2. Check it end to end
```bash
scripts/memory-check.sh
```
You should see `OK: 1.` to `OK: 9.`, then `OK: agent memory works end to end against http://honcho-api:8000`. If a step fails, it says which and why, still deletes its test agents, and says whether anything is left behind in Honcho.

It then says what else your Honcho offers, a line each: messages and sessions, message search, `custom_instructions`, peer cards, `representation` with `search_query`, `chat` with `include_evidence`, the deriver, the conclusions' `level`, `times_derived` and `source_message_ids`, and `schedule_dream`. Each is `works`, `missing` (your Honcho is too old for it) or `not configured` (the deriver, chat and dreams need an LLM configured in Honcho's own `.env`; the line says what's missing). It uses a test peer and session of its own, `memory-check-…`, with ten messages about a made-up person, never your peer or an agent's, and deletes what it made at the end, and at the start whatever an earlier check left (the empty test peer stays: Honcho can't delete a peer). The last line is `OK: Honcho's features: works 9` when everything is there. The deriver and dreams can take up to 3 minutes each. If it says the Memory integration is failing, open **Settings → Sources → Memory**, press **Sync**, and run it again.

Once memory works, **Settings → Sources → Memory** has **Send my words to memory**, **Deriver guidance** and **Nightly dream** (`03:00` by default; empty it for never), and **Settings → Agents → User & Memory** shows what memory keeps about you.

### L3. Export your memories
**When:** any time, and before you change anything in Honcho (an upgrade, a reset).
```bash
scripts/memory-export.sh ~/loam-backups/memories.json
```
It writes every memory your agents keep about you, in Honcho and still waiting in loam, with its agent, source and text, those above standard marked, into that file, readable by you only. It changes nothing. You should see `OK: exported N memories (R above standard, W waiting) to …`. For a spreadsheet, give a name ending `.csv` instead.

### L12. The nightly review of USER.md
**When:** once the nightly dream runs (L2). Each night, an hour after the dream, the agent compares what memory keeps as stable facts about you (its peer card) with USER.md: it adds what's missing and fits, and suggests patches and removals, which wait for you. Before this: the agent's clearance reaches your profile (`restricted`, a new agent's; **Settings → Agents → <agent> → Access**).
```bash
scripts/memory-review-task.sh assistant
```
It says what it does and asks: the assistant gets the task "Review USER.md" every day an hour after **Nightly dream** (**Settings → Sources → Memory**; `04:00` with the default `03:00`), from tomorrow, assigned to it, whose notes say what to do. loam keeps those notes up to date as it does the briefing's. Its soul and access stay as they are. Anything missing (memory on, its nightly dream, the assistant cleared for your profile, **Write** to mark the task done) is a `Still to do:` line; do it and run the script again. You should see `OK: assistant reviews USER.md every night; its suggestions wait for you on Settings → User & Memory`, and the task in your planner tomorrow: move it as any other (the script, run again, leaves it as it is). After a night or two, **Settings → User & Memory** has a badge when suggestions wait, and its **Suggestions** list shows each one's change side by side, its reason and the facts it rests on: **Approve** or **Dismiss**. One that no longer applies because USER.md changed since says so and writes nothing. Memory's card fills after a few nights of your words: until then it finds nothing to do.

### L14. Your past words, into memory
**When:** once, if you used loam with agents before you connected memory. Only your words since memory was on reach Honcho; this sends the rest loam still holds: every comment of yours and every channel message of yours that reached an agent (it mentioned one, one follows the thread, or it was written to one), as if you wrote it today, with its own date. Messages are kept 30 days, so older ones are gone; comments go back to the start. First see how many, and what Honcho's deriver will make of them:
```bash
scripts/memory-backfill.sh --dry-run
```
It writes nothing. It shows how many of your words, comments and messages, by month, how many are above standard, and Honcho's deriver's work: about 8 conclusions a message, each batch a call to your Honcho's LLM. You should see `OK: dry run: N of your words would go to memory; nothing was written`. If that's more than you want to pay for, limit it to a month on, e.g. `--since 2026-09`, in this command and the next. Then:
```bash
scripts/memory-backfill.sh
```
It shows the same and asks. You should see `OK: kept N of your words for memory, oldest first: …`. The memory job sends today's words first, then 50 of these every 30 s, oldest first, so Honcho's deriver sees them in the order they happened; **Settings → Sources → Memory** shows `Backfill: 340 of 1,200 sent` under **Send my words to memory** until all of them are sent. Running it again sends nothing twice: `OK: nothing to send: …`. The next nightly dream consolidates them, as any night.

### L15. How often agents use memory
**When:** whenever you wonder whether your agents use memory. It reads loam's own records only, never Honcho, and shows no memory's text.
```bash
scripts/memory-usage.sh
```
You should see a table, a row per agent and trigger (inbox, manual, schedule, chat), then `OK: N runs of M agents in the last 14 days, since 2026-11-01T12:00:00.000Z` (two weeks back to the millisecond). For each row: how many runs ended, how many called memory at all (*Any recall*: `recall`, `ask_memory` or `search_episodes`), each of those apart, `remember`, how many kept an episode (a chat run keeps none: `-`) and how many had an `ask_memory` refused at its cap of 10 a run. Runs that never ended (expired, crashed) aren't counted. `recall` also counts `owner_card` and `briefing_inputs`' people lookups, which are logged as recalls: for the agent that writes the briefing, its inbox row's `recall` and *Any recall* count those too; read its chat row, `ask_memory` and `search_episodes` instead. Add a number of days for another window, e.g. `scripts/memory-usage.sh 30`.

### L16. Upgrade Honcho
**When:** a new Honcho release is out, and Honcho runs on this host from a compose file `scripts/honcho-upgrade.sh` can read. If a deploy pipeline of yours owns Honcho's compose file, upgrade Honcho there instead: the script says so and changes nothing. Export your memories first (L3).
```bash
scripts/honcho-upgrade.sh honcho-api v3.5.0
```
Give your Honcho API container and the release you want (Honcho's releases are on its GitHub page). It checks first, while Honcho keeps running: that compose here gives Honcho every setting it runs with, that there's room for the backup and the new indexes, and that the release builds or pulls and loads Honcho's settings. If any of that fails, nothing has changed. It says what it'll do and asks. Then it stops Honcho (every workspace on it, not only loam's, for a few minutes), backs its whole database up into `~/loam-backups`, and starts the release, which migrates the database as it starts. You should see `OK: Honcho is at v3.5.0 (…)`, then run L2 again. The backup holds every workspace on that Honcho: it's readable by you only; delete it once the new version has run well for a while.

To go back, while Honcho is still at that release:
```bash
scripts/honcho-upgrade.sh --rollback honcho-api
```
It says when the backup was made and asks. Then it puts back the version before and the database as the backup has it (whatever Honcho kept since is gone, every workspace's), empties Honcho's cache and starts it. You should see `OK: Honcho is back at …`. If it stops partway, fix what it says and run the same command again. Never start the older version without the rollback: a release that changed the database doesn't run on the old version.

### L17. Evaluate memory
**When:** you want to know how well memory answers questions about you. Write about 30 questions from your own history in a file outside this repository, in the shape of `docs/memory-eval-example.json` (made-up people): each with its `category` (`updates`, `timing`, `across sessions`, `roles` or `abstain`, a question memory can't answer), the `question`, and, if you like, the `expected` answer. Then, with your file and a new folder for the answers:
```bash
scripts/memory-eval.sh ~/memory-eval/questions.json ~/memory-eval/answers
```
It asks each question through recall and through Honcho's chat, and writes `answers.csv` (the two answers side by side, with empty score columns), `summary.csv` (a row per category) and `run.json` into that folder, readable by you only. The folder must never be committed: the script refuses one in a git checkout unless that repository ignores it and those files, and never takes one in loam's checkout. If your home folder is itself a git repository, it says so and shows the line to add at the end of its `.gitignore`; or, on macOS, use `/Users/Shared/memory-eval` instead, which it makes readable by you only. A dotfiles repository kept bare, with your home as its work tree, isn't seen: never add the folder to it. It changes nothing; each chat answer costs a call to Honcho's LLM. You should see `OK: N answers to score in …`. Score each answer by hand (0 wrong, 1 partly right, 2 right; for `abstain`, 2 when it says memory doesn't know) and total them per category.

### L18. (Retired) The memory pack's use eval
It ran once, on 2026-11-30, and dropped the pre-loaded memory pack (ADR 0064); its scripts are gone. Delete `~/memory-use-eval` if it's still there: it holds what memory knows about you.

---

## M. Vaults

**Without a git repository:** loam keeps notes itself ([ADR 0072](adr/0072-a-notes-base-kept-in-loam.md)). Settings → Sources → **Add**, kind **Notes kept in loam**, then **Create**: no address, token or code, and none of the steps below. There's one, and no agent reads it until it gets a grant. It's in loam's data volume, `/data/vaults/<its id>`, and every backup holds it (B4): its notes, their history and images. If loam says its folder is missing or damaged, it has changed nothing there. If you moved that folder, put it back as it was, then press **Sync now**. Otherwise restore a backup (B5): that brings the notes back as they were then, and moves what's in the folder aside, whole. Never put an older copy of the folder in its place (the notes written since aren't in it), nor delete or replace it yourself: restore a backup instead.

**When:** for notes you keep in a git repository on GitHub, an Obsidian vault say. Optional. loam keeps a clone of each (two here, Personal and Work, each with a token of its own; connect as many as you have) under `/data/vaults`, pulls what you push every 5 minutes and pushes what changes in loam as commits by `loam (…)`. Each vault's token stays in `/loam/integrations`, where no agent can read it; no agent can reach a vault until it gets a grant. Nothing changes in the repositories' own workflows: anything else that pushes to them (a CI job, another sync) keeps doing so, and loam pulls what it pushes.

### M1. Store each vault's token
On GitHub, signed in to the account that owns the repository, make a **fine-grained token** at https://github.com/settings/personal-access-tokens/new: *Repository access* → **Only select repositories** → that repository; *Permissions* → *Repository* → **Contents: Read and write**. Then:
```bash
scripts/vault-token.sh personal
```
It asks for the token (not shown) and stores it as `VAULT_PERSONAL_TOKEN`. You should see `OK: VAULT_PERSONAL_TOKEN is stored in /loam/integrations`. For a vault in another GitHub account (Work here), signed in to that account, make one for its repository, then:
```bash
scripts/vault-token.sh work
```
You should see `OK: VAULT_WORK_TOKEN is stored in /loam/integrations`. With `.env`, run `scripts/up.sh` next, so loam reads them.

### M2. Connect them
**Without a terminal:** with M1's token made on GitHub, Settings → Setup, "Your notes", connects a vault in the browser: the repository's https address, the branch (empty: its own) and the token, checked first, kept in loam's own store, for one 6-digit code (ADR 0062). It's made as below without `--tag`: private, read and write. `scripts/vault-token.sh` and `scripts/vault-add.sh` keep the token in Infisical or `.env` instead.

```bash
scripts/vault-add.sh --tag personal Personal
```
It asks for the repository's https address (GitHub → the repository → **Code** → **HTTPS**), then shows what it will add (that address, tag `#personal`, its level: restricted when new) and asks. The last line starts `OK: Personal is vault N (added):`, with N its id, followed by the repository's owner/name and branch, e.g. `you/Personal (main)`. Then:
```bash
scripts/vault-add.sh --tag work Work
```
The same for the Work repository (tag `#work`, restricted when new): the last line starts `OK: Work is vault` and says `(added)`. Running either again changes that vault, never adds a second, and keeps its hidden and append-only paths.

Then, before you grant an agent a vault, say what no agent may read: loam → **Settings → Sources** → the vault → **Hidden from agents**, a folder or note a line (private notes, drafts), and **Append-only**, the notes a write may only add to the end of (a log) → **Save**.

### M3. Check them
loam → **Settings → Sources** → **Personal**: once the first clone is done (a few minutes for a large vault), the health dot is green, and under Sources you see the branch, a commit and the number of notes, with your hidden and append-only paths. **Test** shows `reachable, branch main,` with how many notes it has, and `the token may push`. If it says the token can read but not push, make it again with Contents: Read and write (M1). The same for **Work**. Then edit a note in your editor and push it: within 5 minutes (or **Sync now**), Personal's sync log shows `1 updated`.
```bash
scripts/integration-check.sh
```
Pick a vault's id: you should see `ok: reachable, branch main,` and its number of notes.

**Good to know:** if a note is changed in loam and in your editor at the same time and git can't merge them, the vault shows a conflict: both versions are in the note between git's conflict markers, on GitHub too. Resolve it there and push; the next sync clears it. A revoked or expired token makes only that vault **Needs attention**: store a new one with `scripts/vault-token.sh personal --yes` (or `scripts/vault-token.sh work --yes`), then **Sync now**. Backups don't copy the clones: after a restore loam clones again on its own.

---

## O. Granola meetings

**When:** only if you use Granola. loam keeps every meeting note Granola shows it, for good: Granola's free plan shows only the last 30 days. It syncs every evening at 19:30 (and on **Sync now**), reading your notes, the summary and every attendee. Each meeting is also a note of its own in a vault of its own, **Meetings** (a private repository of yours), in its `Transcripts/` folder, where you paste a transcript. loam signs in to Granola itself and keeps the login in its own database, encrypted; no agent can reach Granola or the login, and an agent reads meetings only through a grant on the Meetings vault. This needs a vault token first (M1).

### O1. Make the Meetings repository
On GitHub, signed in to the account that owns Personal's repository, open https://github.com/new: that account as the owner, name **Meetings**, **Private**, tick **Add a README file** (loam can't clone an empty repository), **Create repository**.

### O2. Let Personal's token reach it
The Meetings vault uses Personal's token (`VAULT_PERSONAL_TOKEN`), so no new secret. On https://github.com/settings/personal-access-tokens, open the **Personal** token → **Edit** → *Repository access* → add **Meetings** → **Update**/**Save**. Its permission stays **Contents: Read and write**. (If you skip this, O3 stops and says so.)

### O3. Connect the Meetings vault
```bash
scripts/vault-add.sh --token personal --meetings Meetings
```
It asks for the Meetings repository's https address (GitHub → the repository → **Code** → **HTTPS**), shows what it will add (that address, no tag of its own, its level: restricted when new, Personal's token) and asks. Then it checks loam may push there: you should see `ok: reachable, branch main,` and `the token may push`. If GitHub refuses, it says to give the token the repository (O2); do that and run it again. The last line starts `OK: Meetings is vault` and says Granola's meetings are filed in `Meetings/Transcripts/`.

### O4. Sign loam in to Granola
```bash
scripts/granola-login.sh
```
It adds the source **Granola** (read only, every evening at 19:30) if it isn't there, and prints an address: open it in a browser, sign in to Granola and allow loam. Within 10 minutes of that, the script goes on by itself: it checks the login and ends with `OK: Signed in as` your Granola address `: Granola is source` and its id, `its meetings are filed in Meetings/Transcripts/`. The first sync starts within a minute; with a month of meetings it takes a few minutes, a run a minute, the newest first, and the notes follow, ten every half minute.

### O5. Check it
loam → **Settings → Sources → Granola**: the health dot is green, and the log shows the meetings added. **Test** shows `signed in as` your address, your workspace and plan, and the tools Granola offers. loam → **Notes → Meetings → Transcripts**: one note per meeting, `2026-10-20 Weekly sync` and so on, by `loam (Granola)`.

**Tags:** on the Granola page, **Tag rules**, one a line, the first that matches wins: `domain example.com: #work` (an attendee's address there, or under it; yours never counts) or `title mentoring: #personal #mentoring` (those words in the title); **Default tags** for a meeting none matches. **Save**: every note loam still owns is re-tagged within minutes. To tag one meeting by hand, change its note's `tags:` line in the editor: loam never touches it again (put back the exact line it wrote to hand it back).

**Good to know:** loam writes only what's above the line `## Transcript`, and in the frontmatter only its `tags:` line (see Tags), and only while what's there is what it last wrote: change it, and your version stays (the sync log says so when Granola's changes). Remove that heading, or change it, and loam never writes the note again; move or rename it and loam finds it; delete it and loam doesn't make it again. Paste a transcript under `## Transcript`: that part is always yours. If Granola ends the sign-in (you signed out, or it expired), Granola shows **Needs attention** with `the sign-in stopped working`: run `scripts/granola-login.sh` again. It replaces the login and keeps every meeting. **Never delete the Granola source to sign in again:** deleting it deletes every meeting loam kept, and Granola has only the last 30 days of them (the notes in Meetings stay).

---

## P. Skills

loam keeps a library of skills, each with its versions. Only you can add, see or delete one; no agent can read the library. A skill does something only once you assign it to an agent (P4): each of that agent's runs then gets its latest version, and nothing else. Nothing is imported until you import it. Skills are in the database, so `scripts/backup.sh` and `scripts/restore.sh` carry them with no step of their own.

### P2. Add a skill
Put the skill's folder (its `SKILL.md` at the top) in `~/.claude/skills`, then:
```bash
scripts/skill-import.sh
```
It lists every folder with a `SKILL.md` there, each with what importing it would do: `new`, `unchanged v2`, `v2→v3`, or `refused:` and why (a secret in it, a symlink, a `SKILL.md` without a name, two folders with the same name). Type the number or name of the one you want; nothing else is imported. It shows what loam leaves out (`.venv/`, `__pycache__/`), its warnings and its changes as a diff, and asks before it imports exactly that. The last line is `OK: imported:` with the skill and its new version. A changed skill is imported the same way, as its next version. `--dir` reads another folder.

Or in the browser, for a skill you have as a `.zip` or a folder: loam → Settings → Agents → **Skills** → **Import .zip** or **Import folder**. It shows the same: what's refused (then **Save** stays off), the warnings, what's left out and each file's changes; **Save** imports it as its next version. A skill's page there shows its files and versions, and **Delete skill** removes it with all its versions.

**Warnings don't stop an import**, they say what won't work in a run: a script that calls the network (a run reaches only loam and its model provider; the warning names what loam has for it, such as a send grant for email), a Python library the skill doesn't carry with it (a run installs nothing), or something that looks like a placeholder for a key. **A refusal does:** take the secret out (keep it in `.env` or Infisical) or fix what it names, then run it again. Running it again is always safe: an unchanged skill stays as it is.

### P4. Give an agent a skill
loam → Settings → Agents → the agent → **Access** → **Skills**: tick it, **Save** (a new version; Restore on **Versions** brings back an older version's skills). Its next run gets the skill's latest version. If it has files besides its `SKILL.md`, the page says when the agent needs **Read files** to open them; if it has scripts, it says they run only with bash, and **Grant bash** ticks **Shell** (it reaches what any Shell does: loam and the model provider, and, for an OpenCode agent, your ChatGPT history). Deleting a skill is refused while an agent has it ticked, naming the agents.

---

## Q. Mattermost

**When:** only if you use Mattermost. loam reads an agent's Mattermost bot's direct messages and posts for it, with the bot's token in `/loam/integrations`, where no agent can read it. A post of yours in its DM wakes it, and it answers there, in its thread. Its bot's username should be its name in loam (`assistant`): a mention wakes an agent by that name. The bot must be in your team.

### Q1. Store a token for loam only
In Mattermost → **System Console** → **Integrations** → **Bot Accounts** → the agent's bot → **Create New Token**; copy it. If anything else held a token for that bot (a skill, say), revoke that one there (same page, or **Profile** → **Security** → **Personal Access Tokens** if it was a person's). Then:
```bash
scripts/mattermost-token.sh assistant
```
It asks for the new token (not shown) and, with Infisical, refuses one any agent can read in `/loam/agents`, naming where, before storing anything. It stores it as `MATTERMOST_ASSISTANT_TOKEN` in `/loam/integrations`, then removes `MATTERMOST_PAT` and `mattermost_pat`, the names a skill read a token by, from `/loam/agents` (it asks first). You should see `OK: MATTERMOST_ASSISTANT_TOKEN is stored in /loam/integrations, and no agent holds a Mattermost token; continue with scripts/mattermost-account.sh for assistant, with your server's --url (docs/OPERATIONS.md Q2)`: Q2 is that command. With `.env`, run `scripts/up.sh` first, so loam reads it.

### Q2. Add its account and grant it
```bash
scripts/mattermost-account.sh --url https://chat.example.org assistant
```
Use your own server in place of `https://chat.example.org`. It asks for your own Mattermost username (`owner`). Then loam adds the assistant's account (your server; *read-only enforced by loam only*), tests it, finds its channels (direct messages synced, channels only once you tick them on its page), switches it on, makes your Mattermost user one of your addresses there, and grants the assistant **Send** on it. You should see `OK: assistant's Mattermost account is account … (added): ping ok, user @assistant, … channels; you are @owner; 1 of … synced; level restricted. Its first sync runs within a minute; …`. A new account starts `restricted` (ADR 0066), so a run of the assistant that reads it is at `restricted`: it sends only to you and writes only to restricted or private destinations. To lower it to `standard`, use **Level** on the account's page (Settings → Channels), which takes the 6-digit code. Running it again changes the same account and keeps its level. If it stops with `FAILED:`, the line above says why: `access refused (HTTP 401)` (the token: Q1 again), `Mattermost has no user @…` (your username as Mattermost spells it).

### Q3. Try it
In Mattermost, write `@assistant` a direct message from your own account. After the next sync (a minute), loam → Settings → **Channels** → `assistant on Mattermost` lists it as *You*, and the assistant has an inbox item; its answer comes back in that DM's thread. A post of someone else's there is *Unknown* and wakes nobody. **Settings → Channels → Your addresses** shows your user id with `@owner` beside it. While its account is `restricted` (Q2), the assistant answers only you.

---

## R. GitHub

**When:** for your GitHub accounts, one or more, each kept apart: your own and a work one, say. loam reads each with a token of its own in `/loam/integrations`, where no agent can read it; agents never reach GitHub themselves ([ADR 0063](adr/0063-github-through-loam.md)). loam lists each account's repositories and checks every 5 minutes that the token still works and who can read each one; an agent you grant reads issues and pull requests, their diffs, reviews and CI through loam, and with **read and act** writes as you, each once you allow it (R4). R5 checks loam's writes by hand, once.

### R1. Store each account's token
On GitHub, signed in to the account, make a **fine-grained token** at https://github.com/settings/personal-access-tokens/new: *Resource owner* the account (or the organization whose repositories it reads), *Repository access* **Only select repositories** → those loam may read; *Permissions* → *Repository permissions*: **whatever you want agents to read, Read-only, and Metadata at least**. The token is what decides what an agent reads through loam: a review needs **Issues**, **Pull requests**, **Actions** and **Commit statuses** (the last two are CI), and an agent that reads files, commits and releases needs **Contents**; leave out what agents shouldn't read. **Never Webhooks or Variables**, not even Read-only: they hand agents secret values, a hook's URL and a variable's value. *Metadata: Read-only* comes with any of them. For an agent that writes as you (R4), **Read and write** on what it should write: **Issues** and **Pull requests** for comments, labels and reviews; **Contents** at **Read and write** lets it commit files and merge, so leave that and **Administration** out unless agents should. Every write still waits for you in your Inbox (R4). You can change them later on github.com: the token's value stays the same. Then:
```bash
scripts/github-token.sh
```
It asks which account (its name on GitHub, `octo-owner` in github.com/octo-owner), then for the token (not shown), and stores it as `GITHUB_OCTO_OWNER_TOKEN`. You should see `OK: GITHUB_OCTO_OWNER_TOKEN is stored in /loam/integrations. Next: loam → Settings → Sources → Add → GitHub, account octo-owner, secret GITHUB_OCTO_OWNER_TOKEN (docs/OPERATIONS.md R2)`. Run it again for each other account, signed in to that one on GitHub. With `.env`, run `scripts/up.sh` next, so loam reads them.

### R2. Add each account
loam → **Settings → Sources → Add** → kind **GitHub**: its name (`Personal on GitHub`), the **GitHub account** and its **Tag** (`#personal`, or `#work` for a work account), the secret's name from R1 → **Create**, and the 6-digit code. Then **Test**: you should see `The token is octo-owner's; it sees` and how many repositories, and when it expires. **Discover** lists them, each off. Switch on those loam should check, then **Enable**. Once it has synced, each private repository your account owns says *Restricted, others too* under **Who can read it**: pick **Private, only me** where no one else can read it on GitHub (no collaborators), and no app or workflow copies its issues or comments anywhere else, and type the 6-digit code it asks for. One an organization or someone else owns, and a fork, is always *Restricted, others too*. What agents may read and write there is the token's to decide (R1): there's no second list in loam.

### R3. Check it
loam → **Settings → Sources** → the account: the health dot is green, and the sync log shows a sync every 5 minutes. Under Sources, each repository you switched on says what GitHub says of it: public, private or internal.

**Good to know:** a revoked or expired token makes only that account **Needs attention**: make a new one (R1's page, or **Regenerate** on the token) and store it with `scripts/github-token.sh --yes octo-owner`, then **Sync now**. A week before a token expires its syncs warn you. A repository GitHub no longer shows the token (deleted, or taken off the token) is a warning that names it, and the account's other repositories go on syncing: give the token the repository again, or switch it off. Changing the account or the secret's name asks for a 6-digit code, and so does changing a repository's level, either way; its tag, its schedule and switching repositories on don't. A repository made public, moved to an organization, or found to be a fork, goes back from **Private, only me** to restricted at the next sync.

### R4. Let an agent read GitHub
loam → **Settings → Agents** → the agent → **Access** → **GitHub**: beside the account, **read every repository** (every one switched on, also those you switch on later) or **read some**, then tick those it may read → **Save**. That's a new version of the agent, as any change on that page; no code is asked: a grant moves no secret and names no address. The page says before you save if a repository it would read is private (*restricted* or *private*): reading one restricts the agent, so it can only send to you, like reading your goals. **A fork serves its whole fork network:** through a fork's API an agent can read commits of the repository it came from (`compare`, `commits/{sha}`), so never grant a fork of a **Private, only me** repository to an agent cleared below private. It reads whatever the token may read in those repositories (R1), with `github_api_get` for files, trees, commits, branches, releases and the rest. Nothing while the account is switched off.

You should see, on the agent's **Access** tab under *What the agent can do*, `Reads GitHub: Personal on GitHub (…)`. To check it end to end, ask the agent in **Chat** to review a pull request in a repository it may read, pasting its link (`https://github.com/octo-owner/notes/pull/12`): its run's tools are `list_github_repos`, then `get_github_pull_request`, `get_github_diff` and the others, listed on its **Runs** tab. A pull request in a repository it has no grant on answers that there's no such repository.

**Good to know:** loam asks GitHub about the repository before every read, so one made private on GitHub since the last sync raises the run reading it to its level (restricted or private) from that moment. A diff of any length comes in pages, all of one version: if the pull request is pushed to while the agent reads, it's told to read the diff again from the start, and a page after the first of an unchanged diff costs no rate limit. The token's 5,000 requests an hour are shared with loam's syncs and your own use of GitHub as that user. A diff GitHub itself refuses as too large (about 20,000 lines or 300 files) is read file by file instead. CI is read from GitHub Actions and commit statuses only: if the repository's CI reports through another app's check runs, the agent is told it found none, never that CI passed. An agent with **read and act** makes any write the token may make in those repositories, as you, under your name: comments, issues, labels, reviews, and, if you gave the token Contents or more, commits, merges and branches. **Every write waits in your Inbox**, with what it does in plain words ("commit a file", "merge a pull request"): **Allow once**, **Allow always** (writes of that kind, on that repository, by that agent, from then on: it asks for your 6-digit code) or **Refuse**. What you allowed always is listed on the account's page under **Settings → Sources**, under **Allowed always**, where **Remove** takes it back with no code. **Approving or merging a pull request asks for your 6-digit code**, on Allow once too, and an approval is a kind of its own: allowing reviews always never lets an approval through. An allowed kind still waits when its text has a command for a bot, a link to another site, an @mention or a hidden character (the Inbox says "Allowed always, but held because of what its text holds"), and every agent stays within its hourly limit and 30 an hour on the account. An agent adds only labels the repository has already: loam asks GitHub for each first, since GitHub would make one it hasn't got. A review is of the commit the agent read: if the pull request has new commits (or another base) by the time you allow it, loam refuses it and you **Refuse** it and ask again. An approval can let the pull request's author merge, and it stays on the pull request when they push again unless its branch rule dismisses stale approvals. Give the token only what agents should do (edit it on github.com; its value stays the same): **Issues** and **Pull requests** at **Read and write** for comments and reviews; **Contents** at **Read and write** lets them commit and merge, so leave it out unless they should.

### R5. Check loam's writes by hand, once, on a real token
**When:** once, right after deploying the update that lets agents comment on GitHub (4c), before you **Allow** a held write (the check runs in loam's container, so only once that update is deployed), and again if GitHub's answers ever seem to change. What only GitHub can say: whether a comment by repository id works, how it words a missing permission and a locked conversation, whether a reference shows on the pull request, what it does with labels and reviews (for the next updates). It writes only to a repository made for it.

On github.com, signed in to the account: make a **public** repository named **loam-act-check** (with a README), then a branch with **two commits**, each changing a few lines of one file (adding some and removing some), and open a **pull request** of it. Leave it open. Give the account's token (R1) access to it, with **Issues** and **Pull requests** at **Read and write**. Then:
```bash
scripts/github-act-check.sh
```
It asks which account, runs in loam's container with that account's stored token (never shown), and prints a line per check: `PASS`, `FAIL` or `NOT SEEN`, what GitHub answered, and for which update (4c, 4d, 4e, 4a), then `done: N pass, 0 fail, …`. You should see no `FAIL`. It cleans up what it made, but for one closed issue `loam act-check`, which the next run uses again, and its reviews, which GitHub keeps (their text says so).

## S. Targets: tell another tool when something happens

**When:** you want another tool to react to loam: Home Assistant to turn a light green when a goal tagged `home` is done, n8n or Zapier to log every goal done, a script to know an agent's run failed. loam calls the tool's address (its webhook) with the event, signed, and tries again when it's down ([ADR 0067](adr/0067-targets-signed-deliveries-to-addresses-you-choose.md)). What it sends is the fields you tick, and nothing else: to start with, ids, a goal's title, an agent's name and a run's outcome (every chat reply is a run, so "an agent's run ended" comes with each one). A goal's notes or a run's summary go only if you tick them; comments, files, transcripts, what an agent's tools sent or got, a message and your reading never do.

### S1. Add a target
In the other tool, make a webhook and copy its address (Home Assistant: an automation with a **Webhook** trigger; n8n: a **Webhook** node, its production URL; Zapier: **Webhooks by Zapier** → **Catch Hook**). Then loam → **Settings → Sources** → **Outgoing webhooks** → **Add**: a name, the address, the event (**A goal is done** or **An agent’s run ended**: one each, so a second needs a second target) and, if you like, which of them (goals by tag or assignee, runs by agent or how they went; none ticked sends all), and **This is on my own network** if the tool is on your home network or tailnet (Home Assistant at `http://homeassistant.local:8123` is). Under **What it sends**, tick the fields the tool gets: the sample shows every field the event can send, a goal's `parent` and `progress` each as one, and **As it will be sent** below it shows the body as you tick. **Notes** and **Summary** start unticked: whoever runs the address gets what they say (the first 4,000 characters). A `#private` goal is sent as `"private"`, with no notes or tags; a run raised to private sends its summary as `"private"`. **Send a test** posts the event as you shaped it, with the sample's values and `"test": true`, there now: you should see `… answered 200: it works.` (or another 2xx), and the tool sees the shape it will get. On your own network it says `Save it first, then send a test.`: the switch takes the code, so test it from **Change** once it's saved. Then **Save**, and the 6-digit code. loam shows the signing secret once (`whsec_…`): copy it into the tool if it checks signatures (S2), or keep it somewhere safe.

### S2. Check that it's loam
A tool that can run code checks each request's signature with the secret: any Standard Webhooks library does, and docs/API.md (Targets) has the few lines it takes in Python. Home Assistant, Zapier and IFTTT can't, and don't need to: the address is the secret there, and loam never shows or logs it after you save it, only its host.

### S3. When a target needs attention
loam → **Settings → Sources**: under **Outgoing webhooks**, a target that needs attention says why ("Home Assistant answered 404: check the address. loam dropped a goal.done event after 1 try."). **Deliveries** lists the last 50, with how each went. A target made when loam still sent the daily briefing's event, and that took only that, is paused and says "briefing.sent is gone: choose an event": **Change**, choose one, **Save** with the code, then **Resume**. Ticking or unticking a field, like the event or a filter, takes **Change** and the code; what's already waiting is sent as it was written. Fix the address (**Change**, and the code), or start the tool again: the next delivery that goes through clears it. A delivery loam couldn't send for 20 hours is dropped, not sent later. **New secret** replaces the secret at once, with the code: give the tool the new one straight away, as loam signs everything with it from then on. **Pause** stops deliveries until you resume, without a code. What happens while it's paused isn't sent; deliveries already waiting are sent when you resume, unless they waited 30 days.

---

## Timezone

loam's clock ("today", a task's time, the nightly jobs) runs on `LOAM_TIMEZONE` when `.env` (or Infisical's `/loam`) sets it; otherwise on the zone saved in **Settings → Appearance → Timezone**, UTC until you save one ([ADR 0059](adr/0059-the-timezone-is-a-setting-with-titan-timezone-over-it.md)). A zone saved in Settings applies at once, with no restart; with `LOAM_TIMEZONE` set, Settings shows it but can't change it. Tasks keep their time of day in the new zone; a nightly sync already scheduled runs once more at the moment it was scheduled for.

A new install sets no `LOAM_TIMEZONE`: the first run's **About you** suggests the browser's zone, and Settings → Appearance → Timezone changes it. To fix the zone in the environment instead, which locks it in Settings:
```bash
scripts/timezone.sh Europe/Berlin
scripts/up.sh
```
Use your own zone in place of `Europe/Berlin` (an IANA name, such as `America/New_York`). The first command checks the zone with loam's own image and stores it as `LOAM_TIMEZONE` in `.env` (or Infisical's `/loam`): `OK: loam's clock moves to … at its next start (scripts/up.sh)`. The second restarts loam on it.

Without a zone, `scripts/timezone.sh` stores the zone loam runs with now, so it stays: `OK: loam keeps its clock on …; deploys and starts leave it there`. `make deploy`, `scripts/up.sh` and `scripts/rollback.sh` refuse to move loam's clock to UTC when nothing set a zone (`… would move loam's clock from … to UTC …`): that run is the fix.

---

## F. Emergencies

| Problem | Run | What happens |
|---|---|---|
| The setup link expired or is lost (no account yet) | `scripts/setup-link.sh`; from a release, `install.sh` again | Prints a fresh link, and its QR code for a phone. The one before stops working. Each works once, for 60 minutes |
| Your password leaked, or you want a new one (and know the current one) | loam → Settings → **Password** | Asks for the current password, the new one and the 6-digit code your authenticator shows now (or a recovery code). Your other devices are signed out; this one stays. Wrong answers count toward the login's lockout, as wrong logins do |
| Forgot password, and loam can send you mail | The login page → **Forgot your password?** → your email address | loam emails a link to your main address. It works once, for 30 minutes, and asks for the new password and the 6-digit code your authenticator shows now (or a recovery code). All sessions end, so log in again; a second email, to every one of your email addresses, says the password was changed. Settings → **Password** says whether this works, or what it needs: [below](#a-password-reset-by-email) |
| Forgot password, any other way | `scripts/reset-password.sh`; from a release, `~/loam/reset-password.sh` | Asks for the new password twice. All sessions end, so log in again. Each browser deletes what it keeps for offline, changes not synced yet too, the next time it reaches loam |
| Lost phone, with recovery codes saved | Log in with your password and **Lost your phone? Use a recovery code** | Each code works once. Then `scripts/reset-totp.sh` (from a release, `~/loam/reset-totp.sh`) for a new authenticator, and Settings → Sign-in and devices for a new set of codes |
| Lost phone, logged in to loam | loam on another device → Settings → **Sign-in and devices** → **Revoke** the phone's session | The phone deletes what it keeps of loam, changes not synced too, the next time it reaches loam. Until then it shows what it kept only to someone who can unlock it, and only until 7 days after it last synced; then it asks for a login |
| Lost or changed phone / authenticator | `scripts/reset-totp.sh`; from a release, `~/loam/reset-totp.sh` | Scan the QR code it prints in the terminal and enter a code to confirm. All sessions end, so log in again; each browser deletes what it keeps for offline as for a forgotten password. Also the fix when `LOAM_TOTP_KEY` was changed, or, in a checkout, lost. Secrets saved in Settings → Secrets can't be read with a new key: Settings lists them as "Can't be read"; save each again |
| Locked out after failed logins | `scripts/unlock.sh`; from a release, `~/loam/unlock.sh` | Or wait 15 min |
| A share link went further than it should | loam → Settings → Connections → **Shared links** → **Revoke** it, or **Revoke all** | It answers "This link doesn’t work" from the next request on. Views show how often each was opened |
| A token leaked | loam → Settings → Agents → the agent → **Tokens** → **Revoke** the token, **Issue token**, then `scripts/token-store.sh` with the same name | Replaces it where the agent reads it; update any other place by hand |
| An agent misbehaves | loam → Settings → Agents → the agent → **Pause** | Every token of it gets `403 agent_paused` from its next request, its run in progress ends and its run token stops; **Resume** when fixed |
| Your Claude token leaked or stopped working | `claude setup-token` where Claude Code is installed. From a release, `bash install.sh --agents` with your runtimes, and answer `claude`; in a checkout, `scripts/claude-token.sh --yes` | The next run gets the new token. Runs that fail with "Failed to authenticate" in their summary need this |
| OpenCode runs fail with "… is not supported when using Codex with a ChatGPT account" | `scripts/openai-models.sh` | Lists the models your ChatGPT account offers now (OpenAI retires them). Give the agent one of them as its **Model**, and check it with H10 |
| OpenCode runs fail with "The ChatGPT login stopped working" | **Sign in again** on the ChatGPT card in Settings → Agents → Providers; or from a release, `bash install.sh --agents` with your runtimes, and answer `chatgpt`; in a checkout, `scripts/openai-login.sh --yes` | Signs loam in again (H9). To end the old login everywhere, sign out of all sessions in ChatGPT's security settings first |
| OpenCode runs must stop using your ChatGPT plan | In ChatGPT's security settings, sign out of all sessions; to stop one agent, **Pause** it | loam holds the login in its database; signed out, runs fail with "The ChatGPT login stopped working". After a restore, sign in again as above if OpenCode runs say so |
| Agent runs must stop now | `scripts/orchestrator-switch.sh --stop`. To stop one agent, **Pause** it | Nothing new starts: the orchestrator's container is removed, and a deploy doesn't bring it back; `scripts/orchestrator-switch.sh` does. A run in progress ends within 30 minutes; pausing its agent ends it at once |
| The orchestrator token leaked | loam → Settings → Agents → Orchestrator → **Revoke**, then `scripts/orchestrator-token.sh --yes` | A new one is stored in `/loam/agents`, or `.env`, and the orchestrator restarts with it. The leaked one could only start runs that were due anyway (each run's token acts as its agent for up to 30 minutes), but rotate it. Check the agents' **Runs** for runs you don't recognise |
| loam not loading | `scripts/up.sh` | Starts or recreates loam with the current secrets, on the image it has (B1); if it doesn't get healthy, it prints the last 100 log lines. If that image is what's broken: `scripts/rollback.sh`, or `make deploy` once `main` has the fix |
| An update broke loam | `scripts/rollback.sh` | Back to the image from before the deploy |
| loam won't start: "This database was migrated by a newer loam" | Start the newer version again: `scripts/deploy.sh` from a checkout, `~/loam/update.sh` from a release. Or put back the backup from before the update: `scripts/restore.sh`, and pick the `…-before-….db` one (in `~/loam-backups` from a checkout, `~/loam-backups` from a release, or your `LOAM_BACKUP_DIR`); from a release, `~/loam/update.sh --restore` with it | An older loam stops rather than misread a schema it doesn't know, and leaves the database as it is. A restore replaces everything written since that backup; `scripts/rollback.sh` is the way back that keeps it (§Deploy) |
| Calendar shows old events | Settings → Sources → the source's sync log shows the last error; **Sync now** retries | A red dot with "needs attention" means the secret or the link is wrong: fix it (D3 or E3), then Sync now |
| A mail password leaked | Rotate it at the mail host, then `scripts/mail-login.sh assistant --yes`, with the NAME its account's secret fields already use (`MAIL_<NAME>_PASSWORD`, I3); `--yes` refuses a NAME that isn't stored | loam uses the new one from the next sync; Test on the account's page confirms it |
| Outlook link leaked | Reset the link in Outlook (D2), then `scripts/outlook-link.sh --yes` | loam picks the new one up at the next sync, no restart needed |
| Need to restore data | `scripts/restore.sh` | Pick the day from the list; `scripts/restore.sh --undo` puts back what it replaced |
| The backup or runner-check says attachments are missing or damaged | `scripts/restore.sh --attachments` | Puts back each one from `~/loam-backups/attachments/`, checked against its sha256; changes nothing else |
| loam won't start because the database is damaged | `scripts/restore.sh` | With loam stopped or crash-looping, it restores from a throwaway container of loam's own image on the same volume, as `loam restore --offline` does (one from before that command too, after `scripts/rollback.sh`). It keeps the database it replaces as `loam-before-restore-<time>.db`, so `scripts/restore.sh --undo` puts it back. A file that doesn't open as a database or fails its quick_check, or a WAL without its database, is kept as `loam-damaged-<time>.db*` instead, which `--undo` doesn't put back (it would put back an earlier restore's copy) |

### A password reset by email

The login page's **Forgot your password?** emails a link to set a new password. It needs three things, and Settings → **Password** names the one missing:
- **your main email address**: Settings → You → **Addresses**, one of your email addresses marked as main. The link goes there only, and only when the address typed on the login page is one of yours (in any case);
- **a mail account loam can send from**: your chief of staff (Settings → Agents) with a send grant on exactly one email account, switched on, with an outgoing (SMTP) server. It's the account your daily briefing comes from. The reset mail is loam's own, not the agent's, so the gateway's stop, limits and approvals for agents' messages don't apply to it;
- **loam's address on https**: `LOAM_PUBLIC_URL`, which the link starts with ([INSTALL.md, HTTPS](INSTALL.md#https)). Without it, with an `http://` one, or with one on `localhost` (https or not), loam sends no link: a mail is read anywhere, and a link to `localhost` there would open whatever runs on that computer. Settings → **Password** then says "Set LOAM_PUBLIC_URL to loam's https address".

Whatever is set up, the login page answers the same ("If that's your address, a link is on its way"), so it tells nobody whether an address is yours or whether loam can send mail. The link is `<loam's address>/reset#<token>`: the token is never part of a request's address, so no log has it, and loam stores only its hash. It works once, for 30 minutes; a newer link, or a reset, ends the others. At most 3 requests an hour from one address, and 10 from all of them together (`429` past that). The overall limit counts every request, whatever address was typed, so a `429` says nothing about whose address it was; the price is that someone asking from four or more addresses can keep the link from you, and send you up to 10 of these mails, for an hour at a time. `reset-password.sh` above works whatever the limits say. The page asks for the 6-digit code your authenticator shows now, or a recovery code, so a mailbox alone can't change your password; wrong codes count toward the login's lockout, and a link ends after 5 of them: past that, someone reading your mail needs a new link for each 5 guesses, and each new link is a mail you'd see. A reset ends every session, writes an audit row (`owner.password by email link`) and emails a confirmation to every one of your email addresses, not the main one alone, with what to do if it wasn't you. It holds no secret, and goes as one mail to each address, the main one first, so an address that's refused doesn't stop the others. Making another address your main one, or removing one of yours, in Settings → **Addresses** takes the 6-digit code your authenticator shows now, so a session alone can't send the link elsewhere; sent to all of them, the confirmation still reaches the addresses you had if someone with your session and your code made their own address the main one.

Without any of the three, nothing is sent, and `reset-password.sh` above is the way back. An agent that reads the mailbox your main address is in could read the link too; it can't use it without your authenticator or a recovery code.
