#!/usr/bin/env bash
# Store your Claude subscription token for the agent runners (docs/OPERATIONS.md H2). loam hands it to each run, for that
# run only, as CLAUDE_CODE_OAUTH_TOKEN; runs count against your plan's usage limits. Make the token first, on
# your Mac (it opens the browser to log in to your Claude account, then prints a token starting sk-ant-oat01-):
#   claude setup-token
# This script asks for the token without showing it, checks it looks like one, stores it as
# CLAUDE_CODE_OAUTH_TOKEN in /loam/integrations (where loam reads secrets; folder created if missing) and
# reads it back. scripts/runner-check.sh then tries it for real.
#
# Usage: scripts/claude-token.sh [--yes]
#   --yes   replace a stored token without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_secrets

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$CLAUDE_VAR"
token=""
ask token "Paste the token claude setup-token printed (it isn't shown)" hidden
[[ $token =~ ^sk-ant-oat01-[A-Za-z0-9_-]{20,}$ ]] || fail "that isn't a token from claude setup-token (sk-ant-oat01-…); nothing stored"
set_secret "$SECRET_ROOT/integrations" "$CLAUDE_VAR" "$token"
ok "$CLAUDE_VAR is stored in $(where "$SECRET_ROOT/integrations"); loam hands it to each run. Try it: scripts/runner-check.sh"
