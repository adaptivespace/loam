#!/usr/bin/env bash
# Print a fresh setup link for loam's first run, and its QR code for a phone (docs/INSTALL.md, First login).
# Open it in your browser to make your account. It works once, for 60 minutes, and replaces any link before it.
# Once the account exists there's no link: it says so, and you log in.
#
# Usage: scripts/setup-link.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
docker exec "$CONTAINER" loam setup-link || fail "loam setup-link failed (error above)"
