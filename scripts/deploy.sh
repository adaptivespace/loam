#!/usr/bin/env bash
# Deploy main after merging a PR: pull, rebuild, back up the database, start the new code on a copy of the backup,
# restart, wait until healthy, check from outside.
# Run from anywhere on the host: scripts/deploy.sh (or make deploy). Needs git, docker, curl, and infisical (logged in) when it holds the secrets.
# A backup is taken before the new code starts, because migrations run at startup.
#
# Usage: scripts/deploy.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need git docker curl
[ "$(git branch --show-current)" = main ] || fail "check out main first (on $(git branch --show-current))"
if ! git diff --quiet || ! git diff --cached --quiet; then fail "uncommitted changes; commit or stash them first"; fi
need_secrets

step "Pull main"
if [ -n "${LOAM_DEPLOY_FROM:-}" ]; then # this script again, as the pull below brought it: pulled already
  before=$LOAM_DEPLOY_FROM
  unset LOAM_DEPLOY_FROM
  rev=$(git rev-parse --short HEAD)
  if [ "$(git rev-parse HEAD)" = "$(git rev-parse "$before^{commit}" 2>/dev/null)" ] || ! git merge-base --is-ancestor "$before" HEAD 2>/dev/null; then
    fail "LOAM_DEPLOY_FROM=$before is no commit before HEAD: deploy.sh sets it only for itself, after a pull that moved HEAD. Unset it and run this again; nothing was pulled or changed"
  fi
  echo "Pulled $before..$rev; deploying with the deploy.sh it brought."
elif [ -n "${LOAM_DEPLOY_PULLED:-}" ]; then # scripts/rename-to-loam.sh's, which pulled HEAD before it stopped titan: no
  # pull, so no network needed while loam is down
  [ "$LOAM_DEPLOY_PULLED" = "$(git rev-parse HEAD)" ] ||
    fail "LOAM_DEPLOY_PULLED=$LOAM_DEPLOY_PULLED is not HEAD: scripts/rename-to-loam.sh sets it only for its own deploy, to the commit it pulled. Unset it and run this again; nothing was pulled or changed"
  unset LOAM_DEPLOY_PULLED
  rev=$(git rev-parse --short HEAD)
  echo "Pulled already, by scripts/rename-to-loam.sh; deploying $rev."
else
  before=$(git rev-parse --short HEAD)
  git pull --ff-only
  rev=$(git rev-parse --short HEAD)
  if [ "$before" = "$rev" ]; then
    echo "Already at $rev; rebuilding anyway."
  else
    git log --oneline "$before..$rev"
    # bash goes on with the deploy.sh and lib.sh it read before the pull: the pulled ones deploy what they came with. Once:
    # the new run doesn't pull.
    LOAM_DEPLOY_FROM=$before exec "$(abspath "$0")" "$@"
  fi
fi

# Ctrl-C, a kill or a closed terminal: what to do next. (Trapped, bash first waits for the command it runs.)
restarted=""
backup="" # the backup this deploy took, once it's whole (Back up the database, below)
stopped() {
  if [ -n "$restarted" ]; then
    rollback_hint
    fail "deploy of $rev stopped after loam restarted on it, before its checks were done"
  fi
  fail "deploy of $rev stopped; nothing was restarted: loam runs as it was; run scripts/deploy.sh again"
}
trap stopped INT TERM HUP

# staff-engineer: a host from before the rename runs the titan container on titan's volume. This deploy would start loam
# beside it on a volume of its own, empty: scripts/rename-to-loam.sh moves it first, and runs this deploy itself once
# titan is stopped. Delete this check with that script, once every host moved.
if docker ps --format '{{.Names}}' | grep -qx titan; then
  fail "this host runs titan, loam's container before it was renamed: run scripts/rename-to-loam.sh, which moves its data and secrets and then deploys; nothing was restarted"
fi

keep_networks "this deploy"
keep_timezone "this deploy"

loam_was=$(state) # running, stopped (or stuck restarting) or missing: what this deploy found, for loam:previous
# And its healthcheck's say (compose.yml's: /health, every 30 s): healthy, starting, unhealthy, none without one, or
# missing without a container. A loam that crash-loops runs for a few seconds each time, so running alone doesn't say it
# worked: loam:previous moves (Restart, below) only from running healthy, running none, or missing (loam:local's).
health_was=$(loam_health)

step "Build"
# The image loam's container runs now, by its id: the restart below keeps it as loam:previous, and rolling back is
# re-tagging it, no rebuild and no git needed. That container's image, not loam:local: a deploy stopped between its
# tags and compose up below (or one before an earlier change stopped after its build) leaves loam:local on code that never ran,
# and keeping it would lose the version to go back to. Without a container, loam:local is all there is. --type
# container: an image or a volume called loam never answers.
running_image=$(docker inspect --type container -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true)
[ -n "$running_image" ] || running_image=$(docker image inspect -f '{{.Id}}' loam:local 2>/dev/null || true)
# The new image is loam:candidate until the restart, and only there moves onto loam:local: whatever stops this
# deploy before (a refusal below, an error, Ctrl-C, kill -9, a power cut) leaves loam:local and loam:previous as
# they were. scripts/up.sh starts what loam:local is, unbuilt; nothing starts loam:candidate. On its way
# out this deploy drops that tag (a refused image is then dangling, as any old one is); one left by a deploy that
# couldn't is replaced by the next deploy's build.
CANDIDATE=loam:candidate
partial="" # the backup while it's written (Back up the database, below): a stopped or failed one is never left as a backup
cleanup() {
  docker image rm "$CANDIDATE" >/dev/null 2>&1 || true
  [ -z "$partial" ] || rm -f "$partial"
}
refuse() { fail "$1; nothing was restarted: loam runs as it was"; } # refuse <why>
same_code() { # same_code <image> <image>: the two have the same filesystem layers. The image's commit (LOAM_REVISION, an
  # ENV) and its labels add none, so a commit that changed nothing the image holds (docs, tests, scripts) builds a new id
  # with the same layers. Without layers to compare, not the same. Four inputs outside loam/ and web/ are the image's
  # too: the licence notices (/usr/share/licenses/loam) are collected from scripts/notices.py,
  # scripts/licence_check.py, scripts/licence-texts/ and LICENSE, so a commit that touches only one of them re-runs that
  # layer, and this sees new code (loam:previous moves, as for any code).
  local layers
  layers=$(docker image inspect -f '{{json .RootFS.Layers}}' "$1" 2>/dev/null) && [ -n "$layers" ] &&
    [ "$layers" = "$(docker image inspect -f '{{json .RootFS.Layers}}' "$2" 2>/dev/null)" ]
}
rollback_hint() {
  if docker image inspect loam:previous >/dev/null 2>&1; then
    printf 'Roll back: scripts/rollback.sh\n' >&2
  fi
  if [ -n "$backup" ]; then printf 'Database from before the deploy (scripts/restore.sh puts it back, after the rollback): %s\n' "$backup" >&2; fi
}
cleanup # one left by a deploy that couldn't drop it is never what's checked: a build that doesn't tag it fails the checks
IMAGE=$CANDIDATE compose build # compose.yml names loam's image by LOAM_IMAGE, which compose_loam sets from IMAGE

# Start the new code in throwaway containers: an import error, or two migrations sharing a number (one would never run:
# loam.db.migrations), fails here, while the old loam keeps running. Each entry point in an interpreter of its own, the
# orchestrator first: an import cycle shows only when a module is loaded first, and loam.app loaded first hid one.
for code in 'import loam.orchestrator' 'import loam.app' 'import loam.serve' 'from loam import db; db.migrations()'; do
  if ! docker run --rm --entrypoint python "$CANDIDATE" -c "$code"; then
    refuse "the new image can't load loam (error above)"
  fi
done

step "Back up the database"
# From loam's volume, whether loam runs or not (stopped, crash-looping, or its container gone after compose down), so
# the check below is never skipped while there's data: by compose run, as rollback.sh reads it, in a throwaway
# container of the new image that runs only this. The new image is the one image sure to be there (loam:local may be
# gone too, after docker image prune -a), and compose run mounts the volume compose up starts loam on, so the copy is
# of the data the new code would meet. SQLite's backup API makes a consistent copy while loam keeps running, from
# another container on the same volume too. Not by the state this deploy found (loam_was, minutes ago): a loam that
# crash-loops reads as running for a few seconds at a time, and an exec into it fails once it's restarting again. No
# loam.db there: nothing printed. Without a container, a first start: no database to check against. With one, this
# stops: that volume is likely not loam's (compose run made it anew: another checkout, or another COMPOSE_PROJECT_NAME),
# so a check on it would say nothing of loam's data; or loam's first start failed before it made its database.
# traefik.enable=false: Traefik, where an override gives the service its labels, never routes to this container, even
# where the override drops the healthcheck that keeps it out while it starts.
mkdir -p "$BACKUP_DIR"
taken="$BACKUP_DIR/loam-$(date +%Y-%m-%d-%H%M%S)-before-$rev.db"
partial="$taken.partial"
IMAGE=$CANDIDATE compose run --rm -T --no-deps --label traefik.enable=false --entrypoint python loam -I -c '
import os, shutil, sqlite3, sys, tempfile
from contextlib import closing
if os.path.exists("/data/loam.db"):
    with tempfile.TemporaryDirectory() as folder:
        with closing(sqlite3.connect("/data/loam.db")) as live, closing(sqlite3.connect(f"{folder}/loam.db")) as copy:
            live.backup(copy)
        with open(f"{folder}/loam.db", "rb") as copy:
            shutil.copyfileobj(copy, sys.stdout.buffer)' >"$partial" ||
  fail "couldn't back up the database from loam's volume (error above); nothing was restarted"
if [ -s "$partial" ]; then
  mv -f "$partial" "$taken"
  backup=$taken
  echo "Saved $backup"
else
  [ "$loam_was" = missing ] ||
    fail "loam's container is there, but the volume docker compose mounts from this checkout has no loam.db: is this the checkout (and the COMPOSE_PROJECT_NAME) loam was started from? If loam never got as far as making its database (a first start that failed), remove that container (docker rm -f loam) and run this again. Nothing was restarted"
  before_loam "this deploy"
  echo "loam has no database yet (a first start): nothing to back up."
fi

step "Start the new code on a copy of the database"
# start_on_copy (scripts/lib.sh): what the new code does to the database as it starts, done to a copy of the backup just
# taken, so a migration that fails on your data fails here, and not in a new loam that restarts until it gives up.
if [ -z "$backup" ]; then
  echo "Skipped: there's no database yet to copy; the new version makes it as it starts."
elif ! start_on_copy "$CANDIDATE" "$backup"; then
  refuse "the new code can't start on a copy of the database (error above: a migration, a later step of loam's start, or the copy itself). The database wasn't touched"
fi

step "Restart"
# Only now is the running image the one to go back to. Not when the build made that same image again, or one with the
# same layers (same_code: only the commit it names differs), which would leave loam:previous on the code loam runs and
# lose the version before: a rollback after a broken code PR and then a docs-only one would go back to the broken code.
# Then loam:local is the running image again, so compose up recreates nothing (loam, the orchestrator), and Settings →
# About keeps the commit it was built from, whose code in the image is this one's. Nor when loam wasn't healthy
# (stopped, stuck restarting, unhealthy, or still starting): a deploy that fixes a version that won't start would make
# that one the way back, and lose the version before it, the last one that worked. With no container, loam:local's.
# staff-engineer: a container without a healthcheck (none) goes by running alone, so it never blocks the tag. compose.yml
# has given loam one since #1, so only a container made otherwise (by hand, or an override that disables it) has none;
# for one of those, a crash loop caught running moves the tag as before, and wait_healthy below goes by running too.
new=$CANDIDATE # what the restart starts
case "$loam_was $health_was" in
  "running healthy" | "running none" | missing*) went_well=1 ;;
  *) went_well="" ;;
esac
if [ -z "$went_well" ]; then
  echo "  loam:previous stays as it was: loam wasn't healthy ($loam_was, $health_was), so the image it was on isn't one to go back to."
elif [ -n "$running_image" ] && [ "$running_image" != "$(docker image inspect -f '{{.Id}}' "$CANDIDATE" 2>/dev/null)" ]; then
  if same_code "$running_image" "$CANDIDATE"; then
    new=$running_image
    echo "  The new image holds the code loam runs (only its commit differs): loam keeps its image, and loam:previous stays as it was."
  else
    docker tag "$running_image" loam:previous
  fi
fi
# loam:previous first: stopped between the two tags, loam's image is loam:local and loam:previous both, which
# scripts/up.sh starts unbuilt (only the version before is lost as a way back); the other way round, the image loam
# runs would be no tag's.
docker tag "$new" loam:local
runner_side
restarted=1
compose up -d

step "Wait until healthy"
if ! wait_healthy; then
  rollback_hint
  fail "deploy of $rev failed"
fi
if orchestrator_on && ! orchestrator_stays_up; then
  rollback_hint
  fail "deploy of $rev: loam is healthy, but the orchestrator doesn't stay up, so no agent run starts"
fi

need_url
step "Check $URL"
check_public || fail "deploy of $rev: loam is healthy, but $URL doesn't answer as expected"

# Who the souls' {{chief_of_staff}} names (ADR 0039): migration 83 picks it from the souls; when it can't, this says so
# at once, not first as a refused report.
docker exec loam loam chief-of-staff || echo "Couldn't read your chief of staff; Settings → Agents shows it."
# Who builds the Desk's pages: none picked, none are built.
docker exec loam loam desk-editor || echo "Couldn't read the Desk editor; the Desk's settings shows it."

ok "deployed $rev: $(git log -1 --format=%s)"
