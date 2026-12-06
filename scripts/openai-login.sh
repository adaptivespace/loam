#!/usr/bin/env bash
# Sign loam in to your ChatGPT subscription for OpenCode and Codex agents (docs/OPERATIONS.md H9). loam does the sign-in itself, with
# OpenAI's device code flow: it prints an address and a code; open the address in any browser, sign in to ChatGPT and
# enter the code. loam then keeps the login in its own database, encrypted with LOAM_TOTP_KEY, and refreshes it on
# its own from then on (each refresh replaces the token, which works only once, so nothing else may hold this login).
# Nothing secret is shown. scripts/runner-check.sh --runtime opencode (or codex) then tries it for real.
#
# Usage: scripts/openai-login.sh [--yes]
#   --yes   replace a login loam holds without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
[ -t 0 ] || fail "the sign-in waits for you to enter a code in a browser: run it in a terminal"

if docker exec "$CONTAINER" loam openai-login --check >/dev/null 2>&1; then
  confirm "loam holds a ChatGPT login already. Sign in again and replace it?"
fi
docker exec -it "$CONTAINER" loam openai-login || fail "the sign-in didn't complete (the reason is above); nothing was replaced"
docker exec "$CONTAINER" loam openai-login --check >/dev/null || fail "loam says it signed in, but holds no login; its log says why"
ok "loam holds your ChatGPT login, refreshes it and hands each OpenCode or Codex run an access token. Try it: scripts/runner-check.sh --runtime opencode (or codex)"
