#!/usr/bin/env bash
# loam's clock ("today", a task's time, the nightly jobs) runs on LOAM_TIMEZONE when it's set, and Settings → Appearance → Timezone
# can't change it then; unset, on the zone Settings stores, UTC until you pick one there. Until a later change compose
# made LOAM_TIMEZONE the owner's zone, so loam may run on a zone that nothing stores, and a deploy or a start
# (scripts/deploy.sh, scripts/up.sh) refuses to move it to UTC. This stores it as LOAM_TIMEZONE where the scripts keep
# secrets (Infisical's /loam, or .env): without an argument the zone the loam container runs with, so it stays; with
# one, that zone, checked with loam's own image, which loam moves to at its next start (scripts/up.sh). Safe to run
# again: a zone stored already changes nothing. To change the zone without a restart, use Settings instead.
#
# Usage: scripts/timezone.sh [<zone>]
#   <zone>  an IANA timezone, e.g. Europe/Berlin or America/New_York; by default the one loam runs with
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; -*) fail "unknown option: $1 (see $0 --help)" ;; esac
[ $# -le 1 ] || fail "one zone at most (see $0 --help)"
need docker
need_secrets

if [ $# = 1 ]; then
  zone=$1
  docker image inspect "$IMAGE" >/dev/null 2>&1 || fail "there's no $IMAGE image to check $zone with; start loam first (scripts/up.sh)"
  # staff-engineer: mirrors loam.config.zone inline (an older image has none to call): zoneinfo's list, no localtime
  docker run --rm --network none --entrypoint python "$IMAGE" -c 'import sys, zoneinfo; sys.exit(sys.argv[1] not in zoneinfo.available_timezones() - {"localtime"})' "$zone" >/dev/null 2>&1 ||
    fail "$zone isn't a timezone loam knows; use one like Europe/Berlin"
  said="the zone you named"
else
  zone=$(running_timezone)
  [ -n "$zone" ] || fail "there's no loam container with a LOAM_TIMEZONE to keep; name the zone you want (see $0 --help)"
  said="the zone loam runs with"
fi

stored=$(secret_value "$SECRET_ROOT" LOAM_TIMEZONE 2>/dev/null) || stored=""
if [ "$stored" = "$zone" ]; then
  ok "LOAM_TIMEZONE is $zone in $(where "$SECRET_ROOT") already; nothing changed"
  exit 0
fi
step "Store LOAM_TIMEZONE=$zone, $said, in $(where "$SECRET_ROOT")${stored:+, in place of $stored}"
set_secret "$SECRET_ROOT" LOAM_TIMEZONE "$zone"
if [ "$zone" = "$(running_timezone)" ]; then
  ok "loam keeps its clock on $zone; deploys and starts leave it there"
else
  ok "loam's clock moves to $zone at its next start (scripts/up.sh)"
fi
