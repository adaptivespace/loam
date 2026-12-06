#!/usr/bin/env bash
# Enrol a new authenticator after losing or changing your phone, or after LOAM_TOTP_KEY changed (docs/OPERATIONS.md §F).
# loam prints a QR code in the terminal: scan it, then enter the 6-digit code to confirm.
# Every session ends, so you log in again everywhere.
#
# Usage: scripts/reset-totp.sh [--yes]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
[ -t 0 ] || fail "run it in a terminal: it shows a QR code and asks for a code"
need_running
echo "This replaces your authenticator once you confirm a code from the new one, and logs out every session."
confirm "Reset the authenticator?"
docker exec -it "$CONTAINER" loam reset-totp || fail "the authenticator is unchanged (error above)"
ok "authenticator replaced; log in with a code from it"
