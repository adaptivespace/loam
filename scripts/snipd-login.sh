#!/usr/bin/env bash
# Connect Snipd (docs/OPERATIONS.md J12). loam keeps your Snipd snips in Highlights → Podcasts, each episode with its snips
# in time order, synced every 30 minutes with what you change or delete in Snipd. This adds the source Snipd (or leaves
# it as it is), then loam signs in to Snipd itself, as Snipd's own Obsidian plugin does: it prints an address; open it
# in a browser and sign in to Snipd. The address is a key to your snips until you have: open it yourself, and share it
# with no one. loam keeps the token in its own database, encrypted with LOAM_TOTP_KEY; nothing secret is shown but
# that address. Then it checks the token with Snipd (counts only). Run it again whenever the source says Snipd refused
# the sign-in: it replaces the token and keeps every snip. Never delete the source to sign in again.
#
# Usage: scripts/snipd-login.sh [--yes]
#   --yes   replace a sign-in loam holds without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
[ -t 0 ] || fail "the sign-in waits for you in a browser: run it in a terminal"

step "Connecting Snipd"
echo "loam adds the source Snipd if it isn't there (read only, synced every 30 minutes), then prints an address to sign in at."
if docker exec "$CONTAINER" loam snipd-login --check >/dev/null 2>&1; then
  confirm "loam holds a Snipd sign-in already. Sign in again and replace it? Your snips stay."
fi
docker exec -it "$CONTAINER" loam snipd-login || fail "the sign-in didn't complete (the reason is above); run this again"
held=$(docker exec "$CONTAINER" loam snipd-login --check) || fail "loam says it signed in, but holds no sign-in; its log says why"
id=$(printf '%s' "$held" | cut -f1)

step "Checking it"
docker exec "$CONTAINER" loam integration check "$id" || fail "Snipd didn't take the sign-in (above); run this again"
ok "Signed in: Snipd is source $id. Its first sync runs within a minute, then every 30 minutes: Highlights → Podcasts"
