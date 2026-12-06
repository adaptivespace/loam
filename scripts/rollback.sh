#!/usr/bin/env bash
# Go back to the version that ran before the last scripts/deploy.sh (docs/OPERATIONS.md §Deploy).
# deploy.sh keeps that image as loam:previous; this tags it loam:local again and restarts loam on it.
# The data stays: if the new version ran migrations, the previous version accepts exactly those (it would refuse
# a database a newer loam migrated) and keeps them until a version that knows them starts. If the new version damaged
# data, or the previous one can't run on its migrations, roll back first, then restore the backup deploy.sh printed
# with scripts/restore.sh (docs/OPERATIONS.md §F).
#
# Usage: scripts/rollback.sh [--yes]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker curl
need_secrets
previous=$(docker image inspect -f '{{.Id}}' loam:previous 2>/dev/null) \
  || fail "there's no loam:previous image to go back to (scripts/deploy.sh makes it)"
current=$(docker inspect --type container -f '{{.Image}}' "$CONTAINER" 2>/dev/null || echo none)
health=$(loam_health)
if [ "$current" = "$previous" ] && [ "$health" = healthy ]; then # not healthy: a rollback that stopped half-way, done again
  ok "loam already runs loam:previous; nothing to do"
  exit 0
fi

if orchestrator_on && ! docker run --rm --entrypoint python loam:previous -c 'import loam.orchestrator' >/dev/null 2>&1; then
  fail "loam:previous has no orchestrator, which is switched on: run scripts/orchestrator-switch.sh --stop first (no agent run starts until you deploy again and switch it on)"
fi
keep_timezone "rolling back"
# Where loam:local goes back to if loam:previous can't read the database: the image loam ran; without a container,
# loam:local's
back=$current
[ "$back" != none ] || back=$(docker image inspect -f '{{.Id}}' loam:local 2>/dev/null || echo none)
echo "loam runs image ${current#sha256:}; this restarts it on loam:previous (${previous#sha256:})."
confirm "Roll back?"
# Stopped first: the new version knows every migration, so a start of it (its restart policy restarts it, crashing or
# not) would delete the list loam:previous accepts below, which would then refuse the database.
docker stop "$CONTAINER" >/dev/null 2>&1 || true
docker tag loam:previous loam:local
# In loam:previous, on loam's volume: the migrations it doesn't have, which it may start with (loam.app.accept_rollback).
# staff-engineer: an image from an earlier version has no accept_rollback, and doesn't refuse them either.
accepted=$(compose run --rm -T --no-deps --entrypoint python loam -c 'from loam import app
if hasattr(app, "accept_rollback"):
    print(", ".join(app.accept_rollback("/data/loam.db")))') || {
  if [ "$back" != none ]; then docker tag "$back" loam:local; fi
  fail "loam:previous couldn't read the database (error above), and loam is stopped: run scripts/rollback.sh again, or scripts/up.sh to start loam as it was"
}
if [ -n "$accepted" ]; then echo "  loam:previous starts on the migrations it doesn't have: $accepted"; fi
runner_side
compose up -d
wait_healthy || fail "the previous version isn't healthy either; its log is above. If it can't run on this database, scripts/restore.sh puts back the backup from before the deploy (docs/OPERATIONS.md §F)"
check_public || fail "$URL doesn't answer as expected"
ok "rolled back to loam:previous"
