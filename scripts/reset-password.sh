#!/usr/bin/env bash
# Set a new password when you've forgotten it (docs/OPERATIONS.md §F). loam asks for the new one twice.
# Every session ends, so you log in again everywhere.
#
# Usage: scripts/reset-password.sh [--yes]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
[ -t 0 ] || fail "run it in a terminal: it asks for the new password"
need_running
echo "This sets a new password (at least 12 characters) and logs out every session."
confirm "Reset the password?"
docker exec -it "$CONTAINER" loam reset-password || fail "the password is unchanged (error above)"
ok "password changed; log in with it"
