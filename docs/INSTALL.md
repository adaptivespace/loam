# Installing loam

loam runs as a web application on your machine, as one Docker container that you use in a browser. This guide takes you from nothing to your first goal. [OPERATIONS.md](OPERATIONS.md) covers running it from then on.

From loam's first release on, `install.sh` installs it with Docker alone, without a copy of the repository: [Quick install, from a release](#quick-install-from-a-release), at the end.

**What loam doesn't include.** On its own, loam is a complete planner, reader and notes app. Its AI features rely on two things from elsewhere, and you set them up only if you want them:

- **Agents run in a runtime made by someone else: Claude Code, OpenCode or Codex CLI.** loam doesn't ship any of them: each is published by its maker, under its own licence. When you switch agents on, loam's setup downloads the ones you pick from npm and builds them into a container on your computer. Each needs a subscription of yours: Claude for Claude Code, ChatGPT for OpenCode or Codex. Agents also need Docker Engine 26 or later. See [Agents](#agents-optional).
- **Agent memory needs a [Honcho](https://github.com/plastic-labs/honcho) server of your own.** Honcho is a separate service: loam connects to it, but doesn't run it for you. Without it, agents still work, but they don't remember anything from one run to the next. See [OPERATIONS.md L](OPERATIONS.md#l-agent-memory).

Everything else loam can work with (calendars, mailboxes, a GitHub repository for your notes, Granola, Mattermost) is an account you may already have: [Sources and integrations](#sources-and-integrations-optional).

## What you need

- A machine that stays on, with Linux or macOS. The scripts are bash.
- [Docker](https://docs.docker.com/get-docker/) with Compose 2.24 or later. Check with `docker compose version`.
- `git`, `openssl`, `curl` and `sqlite3` (for backups). Install any that's missing with your system's package manager.
- A copy of loam's repository, from GitHub: `git clone` it with the address its page shows under **Code**. Updates come through git, so a copy downloaded without it won't update.

Run every command in this guide from inside that folder (`cd loam`). To keep secrets in Infisical rather than `.env`, read [Secrets: .env or Infisical](#secrets-env-or-infisical) first.




## Start it

```bash
scripts/first-start.sh
```

It does three things:
1. It checks that Docker answers.
2. It makes loam's key, `LOAM_TOTP_KEY`, and saves it in a file called `.env` in this folder. The key protects your authenticator secret and the secrets you save in loam. **Back up `.env`** somewhere safe, as you would a password: if the key is lost, your authenticator codes stop working (`scripts/reset-totp.sh` then sets you up again), and every secret saved in Settings → Secrets has to be saved again.
3. It builds loam, starts it, waits until it's ready and prints a **setup link**.

You should see `Your setup link.`, the link, and then `OK: loam runs at http://localhost:8484 …`.

It's safe to run again: a key that's there is kept, and so is loam's image, which it starts without building it again (updates come with `make deploy`, [OPERATIONS.md §Deploy](OPERATIONS.md#deploy)).

## First login

1. Open the **setup link** in **Chrome or Firefox**, on the same computer: `http://localhost:8484/setup#…`. It proves you're the one who installed loam, so nobody else who reaches it can make the account first. It works once, for 60 minutes; `scripts/setup-link.sh` prints a fresh one, which replaces it. The login cookie is secure-only: those browsers allow it on plain `http://localhost`, but Safari refuses it, so a login there ends at "Not logged in". Safari works once loam runs on https ([HTTPS](#https)). loam sets up over https or on `localhost` only, never over plain http to another computer, so your password never crosses the network unencrypted.
2. loam asks you to confirm two things: there's no email reset yet (it needs mail set up first), and `.env` must be backed up. Then choose a username and a password of at least 12 characters. You can change the password later in Settings → **Password**, with the current one and a 6-digit code. A forgotten one is reset on the computer loam runs on with `reset-password.sh` ([OPERATIONS.md §F](OPERATIONS.md#f-emergencies)), or, once loam can send you mail and has its https address (`LOAM_PUBLIC_URL`, [HTTPS](#https)), from the login page's **Forgot your password?**: a link by email, with your authenticator's code ([A password reset by email](OPERATIONS.md#a-password-reset-by-email)).
3. Scan the QR code with an authenticator app (any app for 6-digit codes) and enter the code to confirm. On a phone, **Open in your authenticator app** adds it without scanning.
4. Save your ten **recovery codes**: download them, or copy them into your password manager. loam shows them only this once. If you lose your phone, one of them logs you in, with your password, in place of the 6-digit code; each works once. Settings → Sign-in and devices says how many are left, and makes a new set with a fresh 6-digit code, which ends the old one.
5. **About you:** your name, what loam and your agents should call you, and your timezone, filled in from your browser. Each of them can be changed later in Settings, and the whole step skipped.
6. **Done:** what's set up and what you skipped, and a first goal for today, or skip it. You land on the board. Press `?` for the keyboard shortcuts. Two tags, `#work` and `#personal`, are pinned: the Filter button at the bottom right, or the keys `1` and `2`, narrows the board to one of them. Settings → Tags changes the list.

Leave in the middle of steps 5 and 6, and loam goes on where you stopped the next time you open it, on any device. Once you finish or skip them, they don't come back. What you skipped waits in **Settings → Setup**, under "Finish setting up loam", for when you want to do it. That page also shows the address loam is reached at and whether it serves https: both are changed on the computer loam runs on ([HTTPS](#https)).

Add more goals in the Day column, or in a longer one. Log out and back in with your password and a code, to know both work.

A forgotten password, a lost phone or a lockout after wrong passwords each have a one-line fix: [OPERATIONS.md §F](OPERATIONS.md#f-emergencies). For a forgotten password there's also **Forgot your password?** on the login page, which emails you a link once your chief of staff has an email account it sends from, one of your email addresses is your main one, and `LOAM_PUBLIC_URL` is loam's https address; Settings → **Password** says what's missing. `reset-password.sh` stays the way back without mail.

## Your address and timezone

**The address.** The scripts that restart and update loam check that it answers where you reach it, `LOAM_PUBLIC_URL`. If you use loam on this computer only, tell them so, once:
```bash
scripts/https.sh off http://localhost:8484
```
If you reach loam from other devices, the next section sets the address instead.

**The timezone.** loam's clock ("today", a task's time, the nightly jobs) is UTC until you give it your timezone: the first run's **About you** fills in your browser's, and **Settings → Appearance → Timezone** changes it any time (an IANA name such as `Europe/Berlin`, `America/New_York` or `Asia/Tokyo`). It applies at once. If `.env` sets `LOAM_TIMEZONE`, that zone is loam's and Settings shows it but can't change it: [OPERATIONS.md, Timezone](OPERATIONS.md#timezone).

## Use it from your phone and other devices

On this computer alone, plain `http://localhost` is fine. From any other device, loam needs https: its login cookie works over plain http only on `localhost`. There are three ways, below:

- **loam serves https itself** (`LOAM_HTTPS`): on your home network or tailnet with a certificate of its own, or on a domain of yours with Let's Encrypt. See [HTTPS](#https).
- **Tailscale Serve**, if your devices are on a tailnet: nothing to install on a phone. See the end of [HTTPS](#https).
- **A reverse proxy you already run** (Traefik, Caddy, nginx). See [Behind your own reverse proxy](#behind-your-own-reverse-proxy).

Once loam answers at its address, `scripts/check-live.sh` checks it from outside ([OPERATIONS.md B3](OPERATIONS.md#b3-check-it-from-outside)).

**As an app:** on Android, Chrome → ⋮ → **Add to Home screen** → **Install**; in Chrome or another Chromium browser on a computer, the install icon in the address bar. The app opens without the browser's bars, offers loam in Android's Share sheet for links ([OPERATIONS.md J6](OPERATIONS.md#j6-save-a-web-page)), and with no connection opens on what it last read: today's goals and events, the previous week to three weeks ahead, the other horizons' periods around now, with "Offline · last synced …"; anything else says it isn't available offline, and the Reader that it needs a connection. That is kept in the browser's storage on the device, unencrypted, behind the device's lock, until you log out, or its session is revoked in Settings → Sign-in and devices (it's deleted the next time the device reaches loam); offline, 7 days after it last synced the app asks for a login instead of showing it ([ADR 0053](adr/0053-an-app-shell-service-worker.md), [ADR 0055](adr/0055-an-offline-view-in-indexeddb.md), [ADR 0058](adr/0058-a-wipe-on-logout-and-revoke-and-a-7-day-cutoff.md)). Offline you can tick and untick, capture goals and subgoals, and change what you captured: those changes are kept on the device, "Offline · 3 changes waiting", and sent when the connection returns, with loam closed too in Chrome (Background Sync); what the server refuses waits under "Couldn't sync". Anything else that writes needs a connection ([ADR 0057](adr/0057-a-write-ahead-outbox.md)). Logging out with changes not synced asks first, as they go with it; a logout made offline reaches the server the next time loam opens with a connection. It needs https with a certificate the device trusts.

## HTTPS

loam's login cookie needs https, except on `localhost` in Chrome or Firefox: Safari, and any browser that reaches loam by another name or address, can't log in over plain http. loam's image has its own web server for that, Caddy, in front of loam in the same container. `LOAM_HTTPS` picks how loam serves its site:

| `LOAM_HTTPS` | loam is reached at | The certificate |
|---|---|---|
| `off` (the default) | `http://localhost:8484`, on this machine only; or through a reverse proxy of yours (below) | none, or your proxy's |
| `internal` | a name or address on your network or tailnet, e.g. `https://loam.local` or `https://192.168.1.20` | from Caddy's own certificate authority, which each of your devices trusts once |
| `auto` | a domain of yours, e.g. `https://loam.example.com` | from Let's Encrypt, renewed by Caddy |

```bash
scripts/https.sh internal
scripts/up.sh
```

`scripts/https.sh` asks for the name or address (or takes it after the mode), and stores it as `LOAM_PUBLIC_URL`, with the mode as `LOAM_HTTPS`, in `.env` (or Infisical's `/loam`). Caddy needs ports 80 and 443 on this machine, so it also writes `compose.override.yml` publishing them; if you have that file already, it tells you the line to add to it. `scripts/up.sh` then starts loam on it, and checks it answers at the new address. `scripts/https.sh off` goes back: it removes that file again if it holds nothing else, and sets `LOAM_PUBLIC_URL` back to `http://localhost:8484`, or to the address you give it after `off`.

**From a release** ([Quick install](#quick-install-from-a-release)), with no checkout, run `install.sh` again with the new address. It picks the mode by the same rules as the first install, changes `LOAM_PUBLIC_URL` and `LOAM_HTTPS` in `~/loam/.env`, publishes ports 80 and 443 in `compose.override.yml` (or gives you the line to add to yours), and restarts loam there:
```bash
bash install.sh --address loam.local
```
`--address localhost` goes back to this computer only, and removes that file again if it holds nothing else. `--https internal` or `--https auto` alone changes the mode for the address loam has. If you no longer have `install.sh`, download it again, as in step 1 of the quick install; add `--dir` if you installed loam somewhere other than `~/loam`.

- **`internal`:** each of your devices trusts Caddy's root certificate once: [Trust loam's certificate authority](#trust-loams-certificate-authority), below. The name must reach this machine from your devices: its address on your network, a `.local` name your router or macOS gives it, or a tailnet name.
- **`auto`:** the domain's DNS points at this machine, and ports 80 and 443 reach it from the internet (Let's Encrypt checks the domain through them). It must be a public name: not an address, and not a `.local`, `.localhost`, `.lan`, `.internal` or `.home.arpa` name, which are `internal`'s. loam then sends HSTS: browsers keep to https for that domain for a year.
- With either, loam stays on `http://127.0.0.1:8484` for this machine as well.
- **Ports 80 and 443 are published on every interface** of this machine (all its networks, and the internet if your router forwards them). Edit them in `compose.override.yml` to an address of this machine, `192.168.1.20:443:443` say, to serve one network only.
- **Lockouts may be shared:** loam locks an address out after failed logins. On Docker Desktop (macOS, Windows), and for IPv6 clients on Linux, Docker passes connections on from one address of its own, so loam sees every device as that address, and one device's failed logins lock out all of them until the lockout ends or `scripts/unlock.sh` (from a release, `~/loam/unlock.sh`) ends it.
- **Backups leave Caddy's data out:** `scripts/backup.sh` keeps the database and the attachments, not `/data/caddy`, so the CA's key never sits in a backup folder. Restoring a backup into loam's volume keeps it; loam on a new volume makes a new root, which your devices trust anew ([below](#trust-loams-certificate-authority)), and gets its certificate again.
- `scripts/https-check.sh` checks loam answers at its address as it should: http redirects to https, a certificate this machine trusts, HSTS only with `auto`.

### Trust loam's certificate authority

With `internal`, Caddy signs loam's certificate with a certificate authority of its own. A phone or a computer shows loam without a warning, and lets you log in, only once it trusts that authority's root certificate. First export the root:

- **From a release** ([Quick install](#quick-install-from-a-release)), `install.sh` does it on every run with `internal`, right after the setup link: the root is `~/loam/loam-root.crt`, and it prints the root's name and its SHA-256 fingerprint. Trust it on a device before you open the link there, or scan its QR code. Run `bash install.sh` again to see them again: it also exports a root that wasn't there yet when it last ran (Caddy makes it as loam starts; it waits 30 seconds for it).
- **In a checkout,** `scripts/https-trust.sh` exports it to `~/loam-root.crt`, and prints the same.

Then, on each device, once:
- **iPhone or iPad:** send the file to it (AirDrop, or mail it to yourself) and open it there. Then Settings → Profile Downloaded (or General → VPN & Device Management) → Install. Then Settings → General → About → Certificate Trust Settings: switch on the root, by the name printed.
- **Android:** Settings → Security (on a Pixel, Security & privacy → More security settings) → Encryption & credentials → Install a certificate → CA certificate, and pick the file.
- **Mac:** open the file, which adds it to Keychain Access; there, open the root, and under Trust set "When using this certificate" to Always Trust. Or, for every user of the Mac, in a terminal in the file's folder: `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain loam-root.crt` (`loam-root.crt` from a checkout).

Where a device shows the root's SHA-256 fingerprint, it must be the one printed. The root is kept on loam's volume, so it stays the same until you remove the volume.

**Know what you trust:** that root can sign a certificate for any site, not only loam's, and its key is on loam's volume, readable by loam's processes. Whoever runs code in loam, or gets a copy of the volume, could pass for any site on every device that trusts the root. If your devices are on a tailnet, prefer Tailscale Serve (below), which needs no root of your own. To remove the trust: on an iPhone or iPad, Settings → General → VPN & Device Management → the profile → Remove; on Android, Encryption & credentials → User credentials; on a Mac, delete the root in Keychain Access.

**Tailscale Serve instead of `internal`:** if your devices are on a tailnet, Tailscale can serve loam with a certificate every device trusts already, so there's nothing to install on a phone. Nothing in loam is needed for it: keep `LOAM_HTTPS=off`, switch on HTTPS certificates for your tailnet in Tailscale's admin console, set `LOAM_PUBLIC_URL` to the machine's tailnet name with `scripts/https.sh off` followed by that address (`https://<machine>.<tailnet>.ts.net`), and on the machine run `tailscale serve --bg 8484`. Tailscale then forwards to `127.0.0.1:8484`, so loam sees every login through it come from one address: a lockout after failed logins locks out every device at once, until it ends or `scripts/unlock.sh` ends it.

## Behind your own reverse proxy

To reach loam from elsewhere, at `https://loam.example.com` say, put a reverse proxy in front of it that ends TLS. loam's login cookie needs https, except on `localhost`.

**The address must be right before loam's first start.** That start fixes the domain of the UIDs of the events loam makes in your calendars (`…@loam.example.com`), and it never changes after. A loam first started at `localhost` keeps `@localhost`, as would another loam first started there: agents couldn't tell their events apart in a calendar both write to. `install.sh` says so when the two differ.

What loam needs from your proxy:
- **Where it connects to loam from,** which loam believes forwarded headers from, and from nowhere else (`LOAM_TRUSTED_PROXY`). For a proxy in Docker: its container's name, a dot, and the name of the Docker network the two share, such as `traefik.edge` (a bare name may resolve to its address on another network, which loam would never see a request from).
- **What it sends:** the `Host` the browser asked for, `X-Forwarded-Proto: https`, and the browser's address added to `X-Forwarded-For`. Traefik and Caddy do so by themselves. nginx needs `proxy_set_header Host $host;`, `proxy_set_header X-Forwarded-Proto $scheme;` and `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`.
- **Whether Cloudflare sits in front of it** (a Cloudflare Tunnel, or Cloudflare's proxied DNS): then your proxy sees Cloudflare's address, not the visitor's, and loam must read the visitor's from Cloudflare's `CF-Connecting-IP`. Add `,cloudflare` to the proxy's address for that: `traefik.edge,cloudflare`. Every request must then come through Cloudflare: a tunnel does that; with proxied DNS, let only Cloudflare's addresses reach your proxy. Without `,cloudflare`, loam never reads that header, which a client could send with any address to dodge the login lockout.
- loam serves plain http on port 8484 (`LOAM_HTTPS=off`): on a Docker network the two share, the proxy reaches it at `http://loam:8484`. Only a proxy that runs in Docker is supported: one outside Docker on this computer reaches loam through its published port, where loam sees Docker's gateway as the address it connects from, not `127.0.0.1`, so `--proxy 127.0.0.1` would trust nobody.

**From a release** ([Quick install](#quick-install-from-a-release)), with no checkout:
1. Write your proxy's wiring to `~/loam/compose.override.yml` first, so that loam joins your proxy's network at its first start. Docker Compose reads that file by itself, and `install.sh` and `update.sh` keep it. For Traefik, on its Docker network `edge`, with the entry points `web` and `websecure`, and your domain in place of `loam.example.com`:
   ```bash
   mkdir -p ~/loam && cat >~/loam/compose.override.yml <<'EOF'
   services:
     loam:
       labels:
         - "traefik.enable=true"
         - "traefik.docker.network=edge"
         - "traefik.http.routers.loam.rule=Host(`loam.example.com`)"
         - "traefik.http.routers.loam.entrypoints=websecure"
         - "traefik.http.routers.loam.tls=true"
         - "traefik.http.services.loam.loadbalancer.server.port=8484"
         - "traefik.http.routers.loam-http.rule=Host(`loam.example.com`)"
         - "traefik.http.routers.loam-http.entrypoints=web"
         - "traefik.http.routers.loam-http.middlewares=loam-https-redirect"
         - "traefik.http.middlewares.loam-https-redirect.redirectscheme.scheme=https"
         - "traefik.http.middlewares.loam-https-redirect.redirectscheme.permanent=true"
   networks:
     default: # loam's own network is Traefik's, which must exist already
       name: edge
       external: true
   EOF
   ```
2. Install loam at your domain, behind that proxy:
   ```bash
   bash install.sh --address loam.example.com --proxy traefik.edge
   ```
   It writes `LOAM_PUBLIC_URL=https://loam.example.com`, `LOAM_HTTPS=off` and `LOAM_TRUSTED_PROXY=traefik.edge` to `~/loam/.env` before loam's first start, and publishes no ports 80 and 443: loam stays on `127.0.0.1:8484` for this computer as well. It prints the setup link at your domain, which works once your proxy passes it on, and what your proxy must send loam.

   With Cloudflare in front of your proxy, instead:
   ```bash
   bash install.sh --address loam.example.com --proxy traefik.edge,cloudflare
   ```

An install that's there moves behind your proxy with the same command, after step 1, but its events keep the UID domain of its first start. The same goes for `,cloudflare`, added or taken away. `bash install.sh --address localhost` goes back to this computer only, and loam then believes no proxy's headers.

**From a checkout:**
1. Tell loam where it's reached: `scripts/https.sh off https://loam.example.com`, with your address, stores it as `LOAM_PUBLIC_URL`. Then add the address your proxy connects to loam from to `.env`, as `LOAM_TRUSTED_PROXY`:
   ```
   LOAM_TRUSTED_PROXY=traefik.edge
   ```
   With Cloudflare in front of your proxy, `LOAM_TRUSTED_PROXY=traefik.edge,cloudflare` instead.
2. Your proxy's wiring goes in `compose.override.yml` next to `compose.yml`. Docker Compose reads it by itself, and git ignores it, so pulling a new `compose.yml` never touches it. For Traefik, as above, and reached through Traefik only:
   ```yaml
   services:
     loam:
       ports: !reset [] # reached through Traefik only
       labels:
         - "traefik.enable=true"
         - "traefik.docker.network=edge"
         - "traefik.http.routers.loam.rule=Host(`loam.example.com`)"
         - "traefik.http.routers.loam.entrypoints=websecure"
         - "traefik.http.routers.loam.tls=true"
         - "traefik.http.services.loam.loadbalancer.server.port=8484"
         - "traefik.http.routers.loam-http.rule=Host(`loam.example.com`)"
         - "traefik.http.routers.loam-http.entrypoints=web"
         - "traefik.http.routers.loam-http.middlewares=loam-https-redirect"
         - "traefik.http.middlewares.loam-https-redirect.redirectscheme.scheme=https"
         - "traefik.http.middlewares.loam-https-redirect.redirectscheme.permanent=true"
   networks:
     default: # loam's own network is Traefik's, which must exist already
       name: edge
       external: true
   ```
   `scripts/traefik-override.sh loam.example.com edge traefik.edge` writes this for you, with `LOAM_PUBLIC_URL` and `LOAM_TRUSTED_PROXY` in the file instead of `.env`, and checks Compose reads it. With Cloudflare in front of Traefik: `scripts/traefik-override.sh loam.example.com edge traefik.edge,cloudflare`.
3. Start it again: `scripts/up.sh`, which waits until loam is healthy and checks `https://loam.example.com` answers.

Another proxy (Caddy, nginx) works the same way: its network as loam's `default`, as above, or as one more network under `loam:`'s `networks:`, and its address in `LOAM_TRUSTED_PROXY` (`--proxy`). Without `ports: !reset []`, loam stays reachable on `127.0.0.1:8484` too, from this machine only.

## Backups and restore

Everything loam knows is in its database, its attachments and the notes it keeps itself, inside loam's Docker volume (a git vault's notes are on its git host). Back them up to a folder on this computer:
```bash
scripts/backup.sh
```
It copies the database while loam runs, checks the copy, and keeps one copy a day for 14 days in `~/loam-backups` (`--dir` picks another folder). New attachments are copied there too, each checked. You should see `OK: backed up to …`. You need `sqlite3` for it.

Then:
- **Every night:** `scripts/backup.sh --help` prints the exact line for a scheduled job (cron, launchd, or a backup script you already run). [OPERATIONS.md B4](OPERATIONS.md#b4-back-up-every-night) says how.
- **Once, to know it works:** `scripts/restore-drill.sh` backs up, restores, and checks the result ([OPERATIONS.md B5](OPERATIONS.md#b5-restore-drill-once-so-you-know-it-works)).
- **Off this computer:** copy `~/loam-backups` somewhere else as well, such as a second disk or a cloud drive. A backup on the same disk doesn't survive that disk.
- **Your key:** the backup doesn't hold `LOAM_TOTP_KEY`. Keep a copy of `.env` (or your Infisical project) safe too.

To restore, run `scripts/restore.sh` and pick the day from the list. It keeps what it replaces, so `scripts/restore.sh --undo` puts it back. For a readable copy of your goals only (no passwords), `scripts/export.sh` writes JSON.

**On a quick install, loam backs itself up** ([Quick install](#quick-install-from-a-release)), with nothing to schedule: at its first start, then every night at 03:00 in loam's timezone, into the folder `install.sh` asked for (`LOAM_BACKUP_DIR` in `~/loam/.env`, `~/loam-backups` by default), keeping the newest 14. Each backup is the database, checked as `scripts/backup.sh` checks it, and the attachments it doesn't have yet, in `attachments/` beside it. **Settings → Backups** shows how the last one went, changes the time and how many are kept, and gives the command that puts one back:
```bash
~/loam/update.sh --restore ~/loam-backups/loam-2026-12-01-020000Z-scheduled.db
```
It asks first, puts back the database, starts loam, and puts back the attachments it refers to that loam lacks, from the `attachments/` beside the file, each checked against its sha256. Keep `~/loam/.env` safe beside the backups: it holds `LOAM_TOTP_KEY`, which no backup has. On a new computer, put that `.env` in `~/loam` first, run `bash install.sh`, then the restore. Copy the backup folder off this computer too. Anyone who can reach the folder can read the backups (on Linux it's writable for everyone, so loam's container can write to it): keep it inside your home, and check with `ls -ld ~` that only you can enter that (`drwx------` or `drwxr-x---`). Give each loam a folder of its own. If Settings says no backup folder is set, `.env` has no `LOAM_BACKUP_DIR`: add a line such as `LOAM_BACKUP_DIR='/home/you/loam-backups'` there, and run `bash install.sh` again. From a copy of the repository, loam backs itself up the same way once `LOAM_BACKUP_DIR` is set where `docker compose` reads it; [OPERATIONS.md B4](OPERATIONS.md#b4-back-up-every-night) says how that relates to `scripts/backup.sh`.

## Updates

```bash
scripts/deploy.sh
```
(`make deploy` does the same, if you have `make`.) It updates this folder from the repository's `main` branch, backs up the database, builds the new version and tries it on a copy of your data first. Only then does it restart loam, and check it answers at its address. If anything fails before the restart, loam keeps running as it was. You should see `OK: deployed …`.

It refuses to run with changes of your own in this folder, or on another branch than `main`. If the new version misbehaves, `scripts/rollback.sh` goes back to the one before. [OPERATIONS.md §Deploy](OPERATIONS.md#deploy) has the details. It doesn't rebuild the agent runner: when the update changed anything under `runner/`, run `scripts/runner-setup.sh` too ([OPERATIONS.md H8](OPERATIONS.md#h8-after-an-update-that-changed-the-runner)).

## Sources and integrations (optional)

Each of these is a separate service of yours that loam can work with. None is needed, and each one affects only its own feature. Set up the ones you use, in Settings → Sources or Settings → Channels, with the steps in [OPERATIONS.md](OPERATIONS.md).

| Service | What it adds | Steps |
|---|---|---|
| A calendar link (ICS), e.g. Outlook's | Your meetings in the Day and Week columns, read-only | [D](OPERATIONS.md#d-a-calendar-link-read-only) |
| A CalDAV calendar (iCloud, Fastmail) | The same, plus events and time-blocks you create in loam | [E](OPERATIONS.md#e-a-readwrite-calendar-caldav) |
| A calendar app (no service) | Your goals as a calendar others or your phone subscribe to | [G](OPERATIONS.md#g-shared-calendars) |
| A mailbox (IMAP and SMTP), or Outlook.com | Mail an agent reads, and sends from its own address | [I](OPERATIONS.md#i-email-accounts) |
| A mailbox for newsletters only | Newsletters in the Reader | [J5](OPERATIONS.md#j5-the-readers-mailbox) |
| The web (no service) | Saved pages and RSS or Atom feeds in the Reader | [J6, J7](OPERATIONS.md#j6-save-a-web-page) |
| Kindle, through a browser extension | Your Kindle highlights | [J11](OPERATIONS.md#j11-the-kindle-extension) |
| Snipd | Your podcast snips | [J12](OPERATIONS.md#j12-connect-snipd) |
| A git repository on GitHub (an Obsidian vault, say); none is needed for notes kept in loam | Your notes on the Notes page, synced both ways | [M](OPERATIONS.md#m-vaults) |
| Granola | Your meeting notes, kept beyond Granola's 30 days, in a vault | [O](OPERATIONS.md#o-granola-meetings) |
| Mattermost | Direct messages with an agent | [Q](OPERATIONS.md#q-mattermost) |
| Honcho | Memory for agents | [L](OPERATIONS.md#l-agent-memory) |
| Infisical | Your secrets in Infisical rather than in `.env` | [Below](#secrets-env-or-infisical) |

A source's secrets (passwords, tokens, links) go in through a script, never into the app: Settings only names them. The developer guide for adding a kind of source of your own is [INTEGRATIONS.md](INTEGRATIONS.md); agents talk to loam through its API, [API.md](API.md).

## Agents (optional)

loam can hand tasks to AI agents. An agent is a soul (its instructions), a model, and the access you grant it in Settings → Agents. loam decides when it runs; its own small orchestrator starts each run in a locked-down container that reaches only loam and the model's provider. Agents need one of:
- a **Claude** subscription, for agents that run in Claude Code, or
- a **ChatGPT** subscription, for agents that run in OpenCode or Codex CLI.

Claude Code, OpenCode and Codex are the **runtimes**. You pick which ones you set up: the runner, the container agents run in, is built on this computer with only those, and each is downloaded from npm as its maker publishes it, under its own licence (loam never ships them). You can add another later.

Without agents you still have loam's API and MCP endpoint: a token from Settings → Agents lets a program of yours read and write goals ([OPERATIONS.md C](OPERATIONS.md#c-api-tokens)).

From a release ([Quick install](#quick-install-from-a-release)), `install.sh` does it all: with `--agents`, it builds the runner, loam issues the orchestrator's token into `~/loam/.env`, and the orchestrator starts with it. Then it asks which subscription your agents run on, and connects it:
- **`claude`:** on a computer with Claude Code, run `claude setup-token`. It signs in to your Claude account in a browser and prints a token that starts `sk-ant-oat01-`. Answer `claude`, then paste the token when `install.sh` asks for it; it doesn't show it. It goes into `~/loam/.env` as `CLAUDE_CODE_OAUTH_TOKEN`, and loam restarts to read it.
- **`chatgpt`:** loam signs in itself. It prints an address and a code: open the address in any browser, sign in to ChatGPT and enter the code. loam keeps the login in its database, encrypted, and renews it itself.
- **`none`** (or Enter) connects nothing for now.

Run it again, in the folder you downloaded `install.sh` to, with the runtimes the runner has, to add agents to an install without them, or to connect a subscription later or again (a token that leaked or stopped working, say):
```bash
bash install.sh --agents claude-code
```
It asks only in a terminal. Run without one (piped into bash, say), it connects nothing, and says the command to run in one. Settings → Setup → Agents then reads set up, and says whether loam has your subscription. Your ChatGPT subscription can also be connected from a browser, in **Settings → Agents → Providers**; your Claude token only on the computer loam runs on ([ADR 0071](adr/0071-providers-what-agents-run-on-connected-from-settings.md)).

In a checkout, to switch agent runs on, once, in this order ([OPERATIONS.md H](OPERATIONS.md#h-agent-runs) has each step's details). With a **Claude** subscription:
```bash
scripts/orchestrator-token.sh
scripts/claude-token.sh
scripts/runner-setup.sh --runtimes claude-code
scripts/orchestrator-switch.sh
scripts/runner-check.sh
```
With a **ChatGPT** subscription:
```bash
scripts/orchestrator-token.sh
scripts/openai-login.sh
scripts/runner-setup.sh --runtimes opencode
scripts/orchestrator-switch.sh
scripts/runner-check.sh --runtime opencode
```
1. `orchestrator-token.sh` makes the orchestrator's token (H1).
2. `claude-token.sh` stores your Claude token, which `claude setup-token` prints (H2). Once the orchestrator runs, Settings → Setup → Agents says whether loam has it, and picks your chief of staff. `openai-login.sh` signs loam in to ChatGPT instead (H9), for OpenCode or Codex; Settings → Agents → Providers does too, from a browser. With both subscriptions, run both, and set up the runtimes you want: `scripts/runner-setup.sh --runtimes claude-code,opencode`, say.
3. `runner-setup.sh` builds the runner image with the runtimes `--runtimes` names (`claude-code`, `opencode`, `codex`, or several, separated by commas), and starts the two egress proxies and the Docker socket proxy (H4). Run it again with every runtime you want to add one later; without `--runtimes` it keeps the ones the runner has. loam refuses to run an agent whose runtime the runner doesn't have: Settings → Agents marks it, and Run now says the command that adds it.
4. `orchestrator-switch.sh` starts the orchestrator (H14).
5. `runner-check.sh` runs a harmless test agent end to end and checks the runner's network is shut (H7); with `--runtime opencode` or `--runtime codex`, an OpenCode or Codex one (H10).

Then create an agent in Settings → Agents and give it a recurring task, or press **Run now**. `scripts/orchestrator-switch.sh --stop` stops all runs at once.

⚠️ The socket proxy lets the orchestrator create containers, and whoever can create containers can take over this computer. Only the orchestrator reaches it, never loam ([ADR 0004](adr/0004-agent-runner-isolation.md)). If that's more than you want on this machine, don't switch agents on.

In `compose.yml` these services are the `agents` profile (see [Without the scripts](#without-the-scripts)). The scripts don't use that name: they start the runner side once `scripts/runner-setup.sh` has run, and the orchestrator once `scripts/orchestrator-switch.sh` has.

## Secrets: .env or Infisical

loam's secrets (its key, and the passwords and tokens of the sources you add) are kept in one of two places. The checkout decides, once ([ADR 0026](adr/0026-env-file-without-infisical.md)):

- **`.env`, the default.** A file in this folder that only you can read (mode 600). It holds the secrets in plain text, and loam reads it when it starts. It's simple, and enough for most people. Keep it out of git (it is, by `.gitignore`) and out of shared folders, and back it up.
- **[Infisical](https://infisical.com), if you already run it.** Link this checkout to an Infisical project before the first start:
  ```bash
  scripts/infisical-init.sh
  ```
  It asks for the project's id (Infisical → the project → Settings → Project ID), writes it to `.infisical.yaml` or `.infisical.json`, and creates the folder `/loam`. From then on every script reads and stores secrets there (`/loam`, `/loam/integrations` for loam alone, `/loam/agents` for what an agent on this host may read), and stops while `infisical` isn't logged in. It never falls back to `.env`. `scripts/first-start.sh` moves a key that's in `.env` into Infisical. For loam to read `/loam/integrations` itself, give it an identity of its own ([OPERATIONS.md D1](OPERATIONS.md#d1-a-read-only-identity-for-loam-only-with-infisical)).

Either way, a script stores each secret (a password, token or key): you never paste a secret into `.env` or into loam's pages. Settings such as `LOAM_TRUSTED_PROXY` you may add to `.env` yourself. With `.env`, run `scripts/up.sh` after a script stored a new secret, so loam reads it.

## Without the scripts

`compose.yml` needs no network or file of yours besides `.env`. Its services are in profiles:

| Profiles | What runs |
|---|---|
| `core` | loam alone, at `http://127.0.0.1:8484`: this machine only |
| `core,agents` | and what agent runs need: the orchestrator, the Docker socket proxy and the two egress proxies. The orchestrator needs its token in `.env` first (`scripts/orchestrator-token.sh`) |

```bash
docker compose --profile core up -d
COMPOSE_PROFILES=core,agents docker compose up -d
```

With neither profile, `docker compose up` starts nothing. The image is `ghcr.io/adaptivespace/loam`, at `LOAM_VERSION` (`latest` unless `.env` says otherwise). `docker compose build` builds it from this checkout instead, but under that same name, so a later pull replaces your build; to keep a build of your own apart, set `LOAM_IMAGE=loam:local` in `.env`. The scripts in `scripts/` build it from the checkout, as `loam:local`: `scripts/deploy.sh` builds every update (as `loam:candidate`, moved onto `loam:local` at the restart once its checks passed, [OPERATIONS.md §Deploy](OPERATIONS.md#deploy)); `scripts/up.sh` and `scripts/first-start.sh` build it only when there's none yet (the first start), and otherwise start the `loam:local` there is, unbuilt. They start `core`; the egress proxies and the socket proxy only once `scripts/runner-setup.sh` set up the agent runners, and the orchestrator only once `scripts/orchestrator-switch.sh` switched it on. They also tell loam which runtimes the runner has (`LOAM_RUNNER_RUNTIMES`, read from the runner image); started without them, loam doesn't know, and refuses no agent for its runtime.

## Quick install, from a release

**This arrives with loam's first release:** until one is published, install from a checkout, as above.

From a release, with Docker alone: no copy of the repository, no git. You need a Linux or macOS computer that stays on, [Docker](https://docs.docker.com/get-docker/) with Compose 2.24 or later, `curl` and `openssl`.

1. Download `install.sh` from the newest release, on the repository's **Releases** page. Its notes show the command that downloads it and runs it in one go.
2. Run it:
   ```bash
   bash install.sh
   ```
   It asks three things. Enter takes the default in brackets:
   - **Where you'll reach loam:** `localhost`, on this computer only; a name or address on your network or tailnet, such as `loam.local` or `192.168.1.20`, where loam serves https with a certificate authority of its own ([HTTPS](#https), `internal`); or a domain of yours whose DNS points at this computer, such as `loam.example.org`, with a certificate from Let's Encrypt (`auto`). The last two publish ports 80 and 443. A tailnet's name (`….ts.net`) counts as your network's; `--https internal` or `--https auto` overrides the guess. Behind a reverse proxy of yours, run it with `--address` and `--proxy` instead: [Behind your own reverse proxy](#behind-your-own-reverse-proxy).
   - **Where backups go:** `~/loam-backups` by default. loam backs itself up there every night, and `update.sh` before each update ([Backups and restore](#backups-and-restore)).
   - **Agents:** the runtimes to build the agent runner with, on this computer: `claude-code` (a Claude subscription), `opencode` or `codex` (a ChatGPT subscription), several as `claude-code,opencode`, or `none` ([Agents](#agents-optional)). Agents need Docker Engine 26 or later. With agents, loam issues the token of its orchestrator, which starts the agents' runs, into `.env`, and the orchestrator starts with loam.

   It doesn't ask for your timezone: loam's first run in the browser fills in your browser's, and Settings → Appearance → Timezone changes it.

   It checks Docker, Compose and the ports loam needs. Before it uses anything it downloads, it checks the release's signature: the release's `SHA256SUMS` must be signed by this repository's release workflow at that version's tag, which cosign checks in a container of its own (pulled from `ghcr.io`, and reaching Sigstore), and every file must match those sums. A release it can't check, because the signature is wrong or because cosign or Sigstore can't be reached, it refuses: nothing is installed. Then it writes the folder `~/loam`: the release's `compose.yml`, `update.sh` and `uninstall.sh`; `reset-password.sh`, `reset-totp.sh` and `unlock.sh` for emergencies ([OPERATIONS.md §F](OPERATIONS.md#f-emergencies)); the runner's files; and `.env` with loam's new key, the version and your answers. It pulls loam's image by the digest the release's `compose.yml` pins, so a tag moved later can't change what runs, builds the runner if you chose agents, starts loam and prints a **setup link**, with a QR code for your phone when you reach loam at another address than `localhost`. With `internal`, it then exports loam's root certificate, which your devices trust before they open the link ([Trust loam's certificate authority](#trust-loams-certificate-authority)). You should see `Your setup link.`, the link, and then `OK: loam 2026.11.0 runs at http://localhost:8484, installed in /home/you/loam`, with your version, address and folder. Open the link (or scan the code), and [First login](#first-login) goes on from there. It works once, for 60 minutes: run `bash install.sh` again for a fresh one, which replaces it.

Each question has a flag as well, for installing from a script of yours; without a terminal, the defaults answer. `bash install.sh --help` lists them. Running it again changes nothing: it keeps every file in `~/loam`, keeps your answers in `.env`, and starts loam if it's down, the orchestrator with agents, and one-click updates where they're off (below). `--address` and `--https` change an install: they move loam to another address or HTTPS mode ([HTTPS](#https)), and `--proxy` behind a reverse proxy of yours ([Behind your own reverse proxy](#behind-your-own-reverse-proxy)). With `--agents claude-code`, say, it adds agents to an install without them, and the orchestrator's token to `.env`. That token stays as it is while loam takes it. Revoking it in Settings → Agents → Orchestrator stops every agent run at once, and a later `install.sh` or `update.sh` leaves it so; `bash install.sh --agents claude-code`, with your runtimes, issues a new one and switches the runs on again. In a terminal, `--agents` also asks for your Claude or ChatGPT subscription and connects it ([Agents](#agents-optional)).

**Back up `~/loam/.env`** somewhere safe, as you would a password. It holds `LOAM_TOTP_KEY`, which protects your authenticator secret and the secrets you save in loam: no backup of loam's data has it. If you lose or change your phone, `~/loam/reset-totp.sh` sets up a new authenticator ([OPERATIONS.md §F](OPERATIONS.md#f-emergencies)). It can't replace a lost `.env`: loam's data needs that one back.

To update, to the newest release or the one `--version` names:
```bash
~/loam/update.sh
```
First it shows the steps the update needs from you, if any: those of every release since yours, up to the one it moves to, which no script can take for you (a setting in `.env` to change, say). It asks whether they're done, before it changes anything. Without a terminal it stops there, unless you pass `--steps-done` once they're done. An install of `2026.12.0`, the first release, runs the `update.sh` it had at its first update, which doesn't show them: before that update, read the **Action needed** at the top of the notes of every release after `2026.12.0` up to the one you move to, or that release's `actions.txt`, which holds them all. If that update rolls back to `2026.12.0`, take `,cloudflare` off `LOAM_TRUSTED_PROXY` again until the next one: `2026.12.0` can't read it, and believes no proxy. Then it downloads the release, checked as `install.sh` checks it before it reads anything of it (the steps too), and pulls its image by digest; a release it can't check, it refuses, with nothing changed. The `update.sh` of `2026.12.0` doesn't check yet: its first update runs that one, and every update after it is checked. Then it backs up the database, rebuilds the agent runner if you have one, and starts the new version, with the orchestrator. An install with agents from a release before the orchestrator came to the quick install gets it by running `bash install.sh` again, or at its second update: the first one runs the `update.sh` it had. If that doesn't become healthy, or you stop it (Ctrl-C) while it waits, it goes back by itself: to the version before, and to the database as the backup has it, so anything written to loam in between is lost. What the new version left is kept in loam's volume as `loam-before-restore-<time>.db`, or as `loam-damaged-<time>.db*` if it isn't a whole database. If even that fails, it says so, and the one command that puts the backup back once the cause is fixed. You should see `OK: loam runs …, updated from …`.

**Settings → About says when a newer release is out,** with a link to it, the steps it needs by hand, if any, and this command. For that, loam asks GitHub once a day which release is the newest (`api.github.com`), and downloads the release's list of steps from `github.com` when it has one. It sends nothing of yours: GitHub sees your address, as with any download. To stop it, untick **Check for a newer release once a day** on Settings → About. A copy of the repository never asks: it follows `main`, and About says so ([ADR 0069](adr/0069-a-daily-check-for-a-newer-release.md)).

**One click on About's update button** updates loam, on Linux and macOS ([ADR 0070](adr/0070-one-click-updates-through-a-watcher-on-the-host.md)). loam itself can't: `install.sh` sets up what does, on the computer loam runs on. On Linux it's a line in your crontab (`crontab -l` shows it, ending in `# loam: one-click updates, from install.sh`), and on macOS a LaunchAgent, `~/Library/LaunchAgents/loam.update.plist`. Every 5 minutes it runs `~/loam/update.sh --request`, with the folder `docker` is in first on its `PATH`, and the Docker host or context `install.sh` ran with; without a click, that changes nothing. Where it can't be set up, `install.sh` says why and goes on, and About keeps showing the command above instead: on a Linux without cron (on Debian or Ubuntu, `sudo apt install cron`, then run `bash install.sh` again), on a Mac over ssh with nobody logged in at its screen (it loads at the next login there) or with bash switched off under System Settings → General → Login Items, Allow in the Background, and on WSL, which gets none. An install from before one-click updates turns them on by running `bash install.sh` again, as the **Action needed** of the release that brought them says; so does one whose Docker moved (another context, or `docker` in another folder).

`update.sh --request` takes the version the click asked for and updates to exactly that one, as above, with everything it says in `~/loam/update.log` and a line of status on About. It refuses a release with steps by hand (those need the command above), and a version a click's update failed or rolled back here before (listed in `~/loam/.loam-failed`), which `~/loam/update.sh --version <version>` still tries; one that stopped before it changed anything (GitHub or Sigstore out of reach, say), a click tries again. One update runs at a time: another waits (`~/loam/.loam-lock`). An update that was killed, by a power cut say, leaves `~/loam/.loam-update.*` with the version before in it, and no click updates loam until you've looked at it and removed it: About and `update.sh` say so.

To remove loam:
```bash
~/loam/uninstall.sh
```
It stops one-click updates, removing the crontab line or the LaunchAgent, and stops and removes loam's containers. Your data, `~/loam` and the backups stay, so `install.sh` brings loam back as it was. `--delete-data` also deletes loam's data, the runner's images and loam's files in `~/loam`, after asking; the backups stay even then. An `uninstall.sh` from before one-click updates (until an update replaces it, `install.sh` keeps the one there) leaves them behind, failing every 5 minutes and changing nothing. To remove them by hand: on Linux, `crontab -e`, and delete the line that ends in `# loam: one-click updates, from install.sh`; on macOS:
```bash
launchctl bootout gui/$(id -u)/loam.update; rm ~/Library/LaunchAgents/loam.update.plist
```

The rest of this guide uses the scripts in a copy of the repository, `scripts/…`. A quick install has its own `reset-password.sh`, `reset-totp.sh` and `unlock.sh` ([OPERATIONS.md §F](OPERATIONS.md#f-emergencies)), and changes its address and HTTPS mode with `install.sh` ([HTTPS](#https)). Its `install.sh` also exports `internal`'s root for your devices ([Trust loam's certificate authority](#trust-loams-certificate-authority)). It also connects agents to your Claude or ChatGPT subscription, with `install.sh --agents` ([Agents](#agents-optional)). It backs itself up every night, and `update.sh --restore` puts a backup back ([Backups and restore](#backups-and-restore)). It has none of the other scripts yet.
