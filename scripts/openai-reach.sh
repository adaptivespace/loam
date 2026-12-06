#!/usr/bin/env bash
# What else your ChatGPT login opens (docs/OPERATIONS.md H12, ADR 0006). An OpenCode or Codex agent with Shell can read the access
# token a run gets (the same token for both, ADR 0051), and send it to chatgpt.com, the one host its runner reaches. This asks chatgpt.com, with that same kind of
# token, for your conversation history, your shared links and your account profile, the way the ChatGPT web app does:
# GET only, nothing changed. It shows only whether each was allowed or refused, never what came back. Codex's model
# list is asked first, as a control: it must work, or the answer means nothing.
#   OK      every private one is refused: the token is for Codex only, so Shell can't reach your ChatGPT data with it
#   FAILED  one is allowed (keep Shell off for OpenCode and Codex agents), or the answer is unclear
#
# Usage: scripts/openai-reach.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_running
docker exec "$CONTAINER" loam openai-login --check >/dev/null || fail "loam holds no ChatGPT login; run scripts/openai-login.sh first"

step "What a run's ChatGPT access token opens on chatgpt.com"
found=$(docker exec "$CONTAINER" loam openai-reach) || fail "loam couldn't ask (the reason is above)"
control="" allowed="" unclear=""
while IFS=$'\t' read -r what status verdict; do
  echo "  $what → $verdict (HTTP $status)"
  if [ -z "$control" ]; then control=$verdict; continue; fi
  case $verdict in allowed) allowed="$allowed${allowed:+, }$what" ;; unclear) unclear="$unclear${unclear:+, }$what" ;; esac
done <<<"$found"
[ "$control" = allowed ] || fail "Codex's own model list didn't answer, so the rest tells nothing (chatgpt.com may have blocked loam's request); try again later"
[ -z "$allowed" ] || fail "the access token opens $allowed: an OpenCode or Codex agent with Shell could read that and send it to chatgpt.com. Keep Shell off for OpenCode and Codex agents (ADR 0006)"
[ -z "$unclear" ] || fail "chatgpt.com's answer for $unclear was unclear; try again later"
ok "the token is refused on your conversation history, shared links and profile: it opens Codex only, so Shell can't reach your ChatGPT data with it"
