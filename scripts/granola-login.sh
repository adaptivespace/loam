#!/usr/bin/env bash
# Connect Granola (docs/OPERATIONS.md O1). loam keeps every meeting note Granola shows it, for good, synced every evening at
# 19:30: Granola's free plan shows only the last 30 days. This adds the source Granola (or leaves it as it is), then
# loam signs in to Granola itself: it prints an address; open it in a browser, sign in to Granola and allow loam.
# loam keeps the login in its own database, encrypted with LOAM_TOTP_KEY, and refreshes it on its own from then on.
# Nothing secret is shown. Run it again whenever Granola says the sign-in stopped working: it replaces the login and
# keeps every meeting. Never delete the source to sign in again: that deletes the meetings loam kept. With the Meetings
# vault connected (scripts/vault-add.sh --meetings, first), each meeting is also a note in its Transcripts/ folder.
#
# Usage: scripts/granola-login.sh [--yes]
#   --yes   replace a login loam holds without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
[ -t 0 ] || fail "the sign-in waits for you in a browser: run it in a terminal"

step "Connecting Granola"
echo "loam adds the source Granola if it isn't there (read only, synced every evening at 19:30), then prints an address to sign in at."
if docker exec "$CONTAINER" loam granola-login --check >/dev/null 2>&1; then
  confirm "loam holds a Granola login already. Sign in again and replace it? Its meetings stay."
fi
out=$(docker exec "$CONTAINER" loam integration add-granola) || fail "loam couldn't add the source (error above)"
id=$(printf '%s' "$out" | cut -f1) at=$(printf '%s' "$out" | cut -f3) filed=$(printf '%s' "$out" | cut -f4)
docker exec -it "$CONTAINER" loam granola-login || fail "the sign-in didn't complete (the reason is above); run this again"
held=$(docker exec "$CONTAINER" loam granola-login --check) || fail "loam says it signed in, but holds no login; its log says why"

step "Checking it"
docker exec "$CONTAINER" loam integration check "$id" || fail "Granola didn't answer for the login (above); run this again"
if [ "$filed" = - ]; then filed="kept in loam only (scripts/vault-add.sh --meetings files them in a vault)"; else filed="filed in $filed/"; fi
ok "Signed in as $(printf '%s' "$held" | cut -f1): Granola is source $id. Its first sync runs within a minute, then every evening at $at; its meetings are $filed"
