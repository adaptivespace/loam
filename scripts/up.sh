#!/usr/bin/env bash
# Start loam in production, or recreate it after a secret changed (docs/OPERATIONS.md B1, D4, §F "loam not loading").
# Starts loam's image, loam:local, as it is: the version scripts/deploy.sh checked and started, or the one
# scripts/rollback.sh went back to. It builds it from this checkout only when there's none yet (a first start); new code
# comes with deploy.sh, which checks it on a copy of the database first. Starts it with the secrets from
# Infisical /loam or .env, waits until it's healthy and checks the public URL. Your data stays in the volume. If loam
# doesn't become healthy, its last 100 log lines are printed.
#
# Usage: scripts/up.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker curl
need_secrets

keep_networks "starting loam"
keep_timezone "starting loam"

if [ "$(state)" = missing ]; then before_loam "starting loam"; fi

step "Build and start"
runner_side
build_and_start compose

step "Wait until healthy"
wait_healthy || fail "loam isn't healthy; its log is above"

need_url
step "Check $URL"
check_public || fail "loam runs, but $URL doesn't answer as expected (your reverse proxy's or tunnel's hostname?)"
ok "loam is up at $URL"
