# 0070 — One-click updates: loam only asks, and a watcher on the host updates

- **Context:** Settings → About says when a newer release is out, with the steps it needs by hand
  ([ADR 0069](0069-a-daily-check-for-a-newer-release.md)); installing it still means a terminal and `~/loam/update.sh`
  ([ADR 0048](0048-standalone-install-scripts.md)). The owner wants one click there (issue #49) and decided its design
  after a staff-engineer review (2026-12-09). loam holds every other secret and has never had Docker or host access
  ([ADR 0004](0004-agent-runner-isolation.md)); whatever updates loam needs both.
- **Facing:**
  - **loam never gets Docker or host access:** a compromised loam must gain nothing on the host through the button.
  - **Never an update you didn't choose,** and never one that needs a step by hand before that step is done.
  - **One update at a time,** and a failure you can see and act on, from About or, with loam down, from the host.
  - **Nothing new to keep equal:** no seventh copy of the install scripts' shared block (ADR 0048).
- **We decided for:**
  - **loam only asks; a watcher on the host acts.** The click, owner only and with a fresh 6-digit code (its step
    claimed, as in [ADR 0052](0052-recovery-codes.md)), writes one request into loam's data: the version About shows.
    Release installs only (`LOAM_REVISION` a version, as in ADR 0069); a checkout has no button.
  - **A watcher per OS, set up by `install.sh`, removed by `uninstall.sh`,** each spiked on its OS before it is built:
    on Linux a line in the user's crontab, on macOS a launchd LaunchAgent. It runs `update.sh` in request mode every 5
    minutes, with the absolute path of `docker` and the Docker host or context `install.sh` ran with, and holds no logic
    of its own, so it changes with `update.sh` at each update. WSL and Windows get no watcher and keep the copied
    command.
  - **Request mode lives in `update.sh`, no new script,** chosen by an argument older scripts reject, never by an
    environment variable and never by no arguments (an older `update.sh` run with none updates to the newest release:
    an automatic update). It writes `update.log` itself; the watcher discards its own output. Through `docker exec` into
    loam it touches a heartbeat, then takes the request atomically (it can't be read twice, nor lost to a click while
    it's read): one line, which must be a `YYYY.MM.N` version (`VERSION_RE`) or nothing is done. loam owns its data, so
    it could make the request a FIFO or a line without end: every `exec` request mode makes is limited in time and in
    bytes read (bash 3.2's `read -t` and `-n`, and the `docker exec` itself ended when its time is up, not only the
    read; macOS has no `timeout`). The limit on step 3's backup (`docker exec loam loam backup`) is generous, so a large
    database isn't cut off. It installs exactly that version, never "latest"; `REPO` is the stamped script's, never the
    request's; no flag comes from the request (`--steps-done`, `--repo`, `--restore` never do). A version that failed
    is recorded in the install folder on the host, never in loam's data (a compromised loam could erase it there, and a
    rollback's restore replaces the database), and a request for it is refused, so loam can't loop a failing update and
    its rollback; a terminal's `update.sh` can try it again.
    About shows the button only while the heartbeat is fresh, otherwise the command.
  - **Action-needed steps refuse one-click:** when the target's `actions.txt` (#42) has a step for any release after
    the installed one up to the target, request mode stops with "needs a terminal" and the steps, read from the release
    it downloaded, not from loam. About says the same from ADR 0069's check. There's no ticking of steps in the UI.
  - **A lock in `update.sh`,** `mkdir .loam-lock` (outside the stage's `.loam-update.*`, within ADR 0048's `.loam-*`)
    with its process id in it, taken over only when that process is gone, held by request and terminal runs alike.
    Under the lock, request mode checks for a stage a killed run left (`.loam-update.*`, ADR 0048) and refuses if there
    is one: it may hold the only copy of the version before, which is for a person to sort out. `update.log`, the lock
    and the failed-version record join what `uninstall.sh --delete-data` deletes and what `install.sh` takes for an
    earlier run's.
  - **Status and failure:** before each step, request mode pushes a line of status into loam (`docker exec`), which
    About shows as text. A push is best-effort: one that fails or times out never stops or blocks the update. The full
    log goes to `update.log` in the install's folder (`~/loam` by default); loam doesn't know that folder, so its path
    comes in the status lines. A failed update rolls back as ADR 0048 says, and About says so with the log's path. When
    loam doesn't answer after a click, the cached app shell ([ADR 0053](0053-an-app-shell-service-worker.md)) says where
    the log is and what to run.
  - **Verified releases first:** request mode is built on #48 (the image by digest, `SHA256SUMS` signed and checked)
    and fails closed when a release can't be verified.
  - **Existing installs opt in** by running `install.sh` again, shipped as a release's Action-needed step. The order
    doesn't matter: until an update replaces it, the folder's `update.sh` refuses request mode as an unknown argument,
    no heartbeat is touched, and About keeps showing the command.
- **And neglected:**
  - **An updater sidecar loam commands:** it would need the whole Docker API, and loam's orders would choose what
    runs: Docker access by proxy, the split ADR 0004 keeps. The orchestrator, the one container near Docker, reaches it
    only through a socket proxy limited to `/containers`, and takes from loam only which run is due, never what it
    creates.
  - **A shared request folder,** a host folder mounted into loam: loam could plant a symlink for the host side to
    follow, and under rootless Docker its files belong to a mapped uid the host user can't always read or remove.
    `docker exec` needs no mount.
  - **A fallback updater container,** in case the per-OS watchers prove painful: started by `install.sh` outside
    loam's compose project (so an update never recreates it), and, like the watcher, only reading the request, never
    taking commands from loam. It would keep the raw Docker socket mounted for good (root on the host); need an image
    of its own with bash, the docker CLI and compose, to pin and sign; need `~/loam` and `LOAM_BACKUP_DIR` mounted at
    the same paths as on the host (compose's binds, `docker cp` and the build context resolve where the CLI runs); have
    to run as the host user's uid, or `.env` ends up owned by root; and run `update.sh` on a userland it's untested on.
  - **Automatic updates:** a release that breaks, needs a step, or comes from a compromised pipeline would reach every
    install unasked, and a rollback loses what was written since the backup; when loam restarts is the owner's call.
  - **systemd user timers on Linux:** they stop at logout unless lingering is on. **cron on macOS:** it can't reach
    Docker Desktop's credentials.
  - **A new script for request mode:** a seventh copy of the shared block and one more asset to download and update.
- **To achieve:** an update is one click on Linux and macOS; through requests, a compromised loam can at most start an
  update to a newer, verified release of the stamped repository with no steps by hand between, one at a time, and lie
  on its own About page. It can't choose the repository, an older version (`update.sh` refuses one), a version that
  failed, a flag, or anything the host runs; it can't hang a run or keep the lock held (every `exec` is limited); and
  it reads no file on the host and writes none but the update's backup, in the folder it backs up into already.
- **Accepting that:**
  - **The heartbeat and status are only as true as loam:** a compromised loam can show a button that does nothing or a
    status that's false. `update.log` on the host is the record.
  - **The watcher runs `docker exec` into a container that may be compromised:** an escape through `exec` relies on a
    flaw in the container runtime (runc's CVE-2019-5736 and CVE-2024-21626 were of that kind, both fixed), so an
    up-to-date Docker matters more than before. Of what `exec` returns, it reads one line, limited in time and bytes,
    and acts on nothing else.
  - **A request waits up to 5 minutes,** and each one takes a backup and a restart, as any update does.
  - **WSL and Windows keep the terminal,** and so does every release with a step by hand.
  - **An `uninstall.sh` from before this leaves the watcher behind:** with the folder gone, its runs fail and change
    nothing; INSTALL.md says how to remove the crontab line or the LaunchAgent by hand.

Status: implemented (accepted by the owner, 2026-12-09, issue #49): loam's side, request mode and the watchers. It
depends on verified releases (#48) and on Action-needed steps and `--steps-done` (#45); each OS's watcher was spiked
before it was built.

**Implementation (loam's side, #49 part 1).** In `loam/releases.py`, one row in `release_update` (migration 145):
- **The click:** `POST /ui/api/release/update` `{version, code}`, owner session only, a fresh code whose step is claimed
  in the write that stores the request. 409 `checkout`, `not_newer` (not the version About shows), `needs_terminal`
  (Action-needed steps between), `running` (a request was taken in the last hour) or `no_watcher` (heartbeat not
  fresh); otherwise it replaces any request waiting. About reads itself again after a 409, so the command shows.
- **`loam update-take`** (`docker exec <container> loam update-take`): touches the heartbeat and takes the request in
  one write transaction (`BEGIN IMMEDIATE`: a concurrent click waits and lands after it). Prints `YYYY.MM.N` and a
  newline, or nothing: none waits, or it was asked for an hour ago or more (a watcher back from a sleep, a restored
  backup), or it isn't newer than the running `LOAM_REVISION` (each dropped). Exit 0 either way;
  1, with a line on stderr, only on its own failure; 2 from a loam that predates the command (argparse).
- **`loam update-status <text>`:** stores one line with its time, the newest in place of the last; control characters
  and runs of white space become one space, cut at 300 characters. Exit 0; 1 when nothing is left of it, or on failure.
  About shows it as text.
- **Fresh:** the heartbeat within 11 minutes of loam's clock (`releases.FRESH`): one missed 5-minute run keeps the
  button, two take it away. **Taken:** for an hour after a request was taken (`releases.ASKED_FOR`, `taken_at`),
  About shows no button, but the command, and says the host took the update and where its log is if the status line
  says it failed or was refused. loam can't tell how a run ended (a rollback restores `taken_at` with the data; a
  refused run sets it too), so the words hold in every outcome; a terminal's `update.sh` waits at the host's lock.
- **Down after a click:** the browser keeps the click for an hour (`loam-update-asked` in localStorage); while loam
  doesn't answer, the cached shell's "Can't reach loam" and "Needs a connection" pages say it may be updating, that the
  log is `~/loam/update.log` by default and to run `~/loam/update.sh` if it doesn't come back.

**Implementation (request mode, #49 part 2).** In `install/update.sh`, `update.sh --request`:
- **Alone:** with any other argument it refuses, so a click chooses the version and nothing else.
- **The lock** (`.loam-lock/pid`) is the first thing every run takes, `--restore` too, before it reads `.env` or calls
  docker: a run that waited reads the `LOAM_VERSION` the one before it left (a terminal's `--version` that waited out a
  click's newer update refuses an older one, never installs it over a database the newer migrated), and a stuck Docker
  daemon can't pile up the watcher's runs. A terminal's run waits for it, saying which process holds it; request mode
  exits 0 without a look. One whose process is gone (`kill -0`, or `ps -p` for another user's) is taken over. Ceiling:
  a process id reused since (after a restart) holds it until it's removed by hand, as the message says, and two runs
  taking over the same stale lock at once could both go on; each needs a killed run, which leaves its stage.
- **The take:** under the lock, with the stamped `REPO` and loam running (else no look), `bounded 20 docker exec loam
  loam update-take | head -c 64`. Nothing and exit 0 is the usual look, which writes nothing anywhere; anything but one
  line that is `VERSION_RE` (a failed exec, a timeout, two lines, more than 64 bytes) does nothing, and its bytes are
  never printed. `head -c` bounds the bytes as `read -n` would, without its count per locale's character, and closes
  the pipe, so the exec ends on its next write; `bounded` ends it on time.
- **A stage a killed run left** (`.loam-update.*`) is checked after the take, so only when a click waits: that click is
  refused, once, with the reason in About and the log, and the heartbeat stays fresh; nothing is logged while nobody
  clicks. A terminal's run says, after the lock, that one-click stays off until the stage is looked at and removed.
- **`update.log`** (mode 600) starts with a dated line at a run's first take and holds all it prints.
- **Status lines:** `loam update-status -- "Update to loam X (log: <folder>/update.log): <step>"` before each of the six
  steps and once it runs X, the log's path first as loam keeps 300 characters; each bounded to 20 s, and one loam
  doesn't take is a line in the log, nothing more. A run that took a request and failed pushes `it stopped: <the
  FAILED line's reason>` from the EXIT trap, so after a rollback's restore and restart (loam stopped: the push fails,
  the log has it). `fail` keeps its reason in `_failed` for that (the shared block).
- **The failed record** (`.loam-failed`, a version a line) gets a version a request took that isn't running at the
  end, once the run got to step 3's backup: a rollback, a failed backup or runner build. Before that nothing changed
  (Sigstore or the network out of reach, steps by hand, an older version), so a click tries it again, or shows the
  steps again: what the record is for, no loop of updates and rollbacks, holds. A request for a recorded version is
  refused at step 1, before any download; a terminal's `update.sh --version X` tries it, and doesn't read the record.
- **Steps by hand** are read from the verified `actions.txt`, as a terminal's run reads them; request mode then stops:
  "needs a terminal", the steps, and the command with `--steps-done`.
- **Step 3's backup** is copied out of loam into the stage (`mktemp -d`, which loam can't write), checked there (a
  regular file, not a symlink: `docker cp` copies one loam made as one; its size against loam's), and only then moved
  into `LOAM_BACKUP_DIR`, refused if its name is taken. loam writes that folder (`/backups`) and the name is known to
  the second, and `docker cp` writes through a symlink at its destination, even a dangling one: a link there would have
  had a click overwrite a file of the host's (`update.sh`). Ceiling (`staff-engineer:`): a link made between the check
  and the `mv`, to a folder, puts the backup in that folder under its own name; a backup folder loam can't write is the
  way out. A request makes the backup run where only a terminal did, which is why this is here.
- **Every `docker exec` it makes is bounded:** the take and the pushes 20 s; step 3's backup and its `docker cp` 3600 s
  (a huge sparse file can't hold the lock for hours), its size 60 s and 32 bytes; the orchestrator's token and check
  (shared block) 60 s and 100 bytes or 4 kB. `bounded` counts by the clock (`SECONDS`) and sends a KILL 5 s after the
  TERM, as docker on a stuck daemon may not end on a TERM.
- `update.log`, `.loam-lock` and `.loam-failed` are an earlier run's files to `install.sh`, and `uninstall.sh
  --delete-data` deletes them. Not run on Docker (none in the development container): `tests/test_install.py` runs it
  against `tests/fake_bin/docker` (whose `cp` writes through a destination symlink, as `docker cp` does) and loam's own
  `update-take` and `update-status`.

**Implementation (the watchers, #49 part 3).** In `install/install.sh` (its step 9, `watch`) and `install/uninstall.sh`
(`unwatch`):
- **Spiked on the owner's hosts (2026-12-09):** macOS (OrbStack's context, `/opt/homebrew/bin/docker`, a LaunchAgent,
  launchd's bare `PATH` `/usr/bin:/bin:/usr/sbin:/sbin`) and two Linux hosts (crontab, `/usr/bin/docker`, context
  `default`, cron's `PATH` `/usr/bin:/bin`) ran `docker version`, compose, `exec`, a pull, the pinned cosign image
  checking against Sigstore and bash 3.2's `read -t -n`. One bug came of it, below: `grep -v` on a crontab.
- **What runs:** `/bin/bash <folder>/update.sh --request` every 5 minutes, its output discarded (`update.log` is
  update.sh's own), with `PATH` the folder `command -v docker` finds first (Docker Desktop's credential helper sits beside
  docker), then `/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`; `DOCKER_HOST` when install.sh ran with one, else
  `DOCKER_CONTEXT` as `docker context show` gives it (none if it fails); and `HOME`. Nothing else: no logic of its own.
- **Linux:** one line in the user's crontab, ending in the marker `# loam: one-click updates, from install.sh`. A run
  keeps every other line byte for byte and replaces any line with the marker, so it's never doubled; it writes the
  crontab only when the result differs. The values are quoted for cron's `sh` with `printf %q`, and each `%` escaped,
  as cron reads one as a line break. A value with a control character is refused, and so is a line in which `%q` wrote
  bash's `$'…'`: it does for a byte it can't print in the locale (any beyond ASCII with `LC_ALL=C`, as on a bare server),
  and cron's `sh` (dash) reads that as it is, a path that isn't there (a quote in it could even start a command).
  `grep -vF` runs with `LC_ALL=C`, as GNU grep 3.5 and later, in a UTF-8 locale, take a line that isn't UTF-8 for a
  binary file's and drop it, exit 0. It exits 1 when no line is left (an empty crontab, or only the watcher's), which
  under `pipefail` ended the script without a word in the spike, and 2 on an error: `{ LC_ALL=C grep -vF … || [ $? = 1
  ]; }`, and a failure leaves the crontab as it is (the lines read so far would replace it). `crontab -l` fails with no
  crontab too: only that failure (`no crontab`, busybox's `No such file`) counts as empty; any other leaves the crontab
  unwritten and one-click off, as writing it then could lose the user's lines. `/bin/bash` that isn't there is off too.
- **macOS:** `~/Library/LaunchAgents/loam.update.plist` (label `loam.update`): `ProgramArguments`, the
  `EnvironmentVariables` above (XML-escaped), `StartInterval` 300, `RunAtLoad` false, stdout and stderr `/dev/null`.
  Written when it differs: beside it (`mktemp`, mode 644 whatever the umask, as launchd refuses a plist others can
  write), then moved in its place, so a failed write leaves the one there, loaded. Then `launchctl bootout
  gui/<uid>/loam.update` (failing when none is loaded) and `launchctl bootstrap gui/<uid> <plist>`; the same plist,
  loaded (`launchctl print`), is left as it is, so a run over ssh never unloads a watcher that works. A bootout ends the
  agent's run, with a TERM and a KILL some 20 s later: an update, its rollback too, would stop half-way. So while the
  agent is loaded and `.loam-lock/pid` is a process that's there, it stays as it is, and install.sh says to run it again
  once the update is done.
- **Off, never failed:** with no `crontab` command (a minimal Debian: it says to install cron), a `crontab -l` that
  fails otherwise, a crontab or plist that can't be written, or a `bootstrap` that fails (over ssh, nobody logged in at
  the Mac's screen, when the plist stays and loads at the next login there; or bash switched off under System Settings →
  General → Login Items, Allow in the Background), install.sh says one-click stays off and why,
  and completes: About shows the command while no heartbeat comes. WSL (Linux whose `uname -r` names Microsoft, as
  its `/proc/version` does) and any other system get none, in one line. Step 9 runs after loam is healthy and before
  the setup link and the steps that may stop the install (the orchestrator, the subscription).
- **uninstall.sh,** in every mode, first boots out `gui/<uid>/loam.update` (even with its plist gone) and deletes the
  plist if there is one, and takes the marker's line out of the crontab if it's there, keeping the rest byte for byte,
  as install.sh does (an empty crontab is fine). A crontab that can't be read (but for none at all) or rewritten is a
  line saying how to do it by hand, not a stop. INSTALL.md says how to remove either by hand for an `uninstall.sh` from
  before this, which an install keeps until its next update.
- **Opting in:** install/actions/one-click-updates.txt, the release's Action-needed step: run the install command
  again. That release refuses one-click itself, as any with a step does.
- `staff-engineer:` `/bin/bash` on Linux too, as on macOS: every supported host has it but NixOS, where install.sh
  says one-click stays off and About keeps the command.
- Not run on a real cron or launchd here (no Docker, no macOS in the development container): `tests/test_install.py`
  runs install.sh and uninstall.sh against `tests/fake_cron/crontab` (the crontab a file), `tests/fake_bin/launchctl`
  and `tests/fake_bin/uname`, checks the plist with `plistlib`, and runs the crontab line as cron would (`sh -c`, cron's
  bare environment, `\%` read back as `%`) to see it reach loam's `update-take` through docker's folder on its `PATH`.
