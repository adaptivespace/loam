#!/usr/bin/env bash
# Keep loam on the Docker networks it's on that compose.yml no longer gives it, so the next
# deploy doesn't cut it off from what it reaches there: Honcho, Infisical, a mail server on this host. Run it after the
# pull that changed compose.yml, before loam is started with it. It writes them into compose.override.yml next to
# compose.yml: not in git, and read by docker compose by itself, so every script that starts loam uses it.
# scripts/deploy.sh and scripts/up.sh stop before they restart loam if loam would leave one, and say to run this;
# runner-setup.sh and rollback.sh don't check. loam's own networks (those its Compose project made) come and go with
# compose.yml and are never kept. Then it checks docker compose reads the files and keeps loam on all of them. It
# doesn't restart loam: the next deploy does.
# Safe to run again: with nothing to keep, nothing changes. An override file that's already there is never changed: it
# says what to add to it.
#
# Usage: scripts/keep-networks.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

OVERRIDE=compose.override.yml
case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running

step "Networks loam would leave"
lost=$(networks_lost) || fail "couldn't compare loam's networks with docker compose's config (error above)"
if [ -z "$lost" ]; then
  ok "docker compose keeps loam on every network it's on; nothing to keep"
  exit 0
fi
kept=$(tr '\n' ' ' <<<"$lost" | sed 's/ $//; s/ /, /g')
echo "  loam is on $kept, which compose.yml doesn't give it."

# A list, as compose.yml's: compose adds an override's list of a service's networks to the base's. Each under a
# key of its own, host-…, so a network called as one of compose.yml's keys (runners, say) doesn't replace it.
services=$(while IFS= read -r n; do printf '      - host-%s\n' "$n"; done <<<"$lost")
networks=$(while IFS= read -r n; do printf '  host-%s:\n    external: true\n    name: %s\n' "$n" "$n"; done <<<"$lost")
# Compose reads the first of these it finds; a new compose.override.yml would hide any of the others.
for f in compose.override.yml compose.override.yaml docker-compose.override.yml docker-compose.override.yaml; do
  [ ! -e "$f" ] || fail "$f is there already, and this doesn't change it: add loam's networks to it yourself. Under services: loam: networks:, the lines
$services
and under its top-level networks:
$networks
Then run this again"
done

step "Write $OVERRIDE"
cat >"$OVERRIDE" <<EOF
# Written by scripts/keep-networks.sh: loam stays on these Docker networks of this host, which compose.yml
# doesn't give it. Not in git (.gitignore); docker compose reads it by itself. Yours to edit: the script never rewrites it.
services:
  loam:
    networks:
$services
networks:
$networks
EOF
echo "  Wrote $OVERRIDE."

step "docker compose keeps loam on them"
# A file compose can't use comes out again, so that a run after the fix writes it anew.
if ! lost=$(networks_lost); then
  rm -f "$OVERRIDE"
  fail "docker compose doesn't read the $OVERRIDE this wrote (error above); it's removed again. Run this again once that's fixed"
fi
if [ -n "$lost" ]; then
  rm -f "$OVERRIDE"
  fail "with the $OVERRIDE this wrote, docker compose would still take loam off $(tr '\n' ' ' <<<"$lost" | sed 's/ $//'); it's removed again"
fi
echo "  It does."
ok "$OVERRIDE keeps loam on $kept; the next deploy (make deploy) applies it"
