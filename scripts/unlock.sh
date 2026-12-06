#!/usr/bin/env bash
# End every login lockout now instead of waiting 15 minutes (docs/OPERATIONS.md B3, §F).
# The failed attempts stay in the log, marked cleared.
#
# Usage: scripts/unlock.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
docker exec "$CONTAINER" loam unlock || fail "loam unlock failed (error above)"
ok "lockouts cleared; log in again"
