#!/usr/bin/env bash
# Store an API token in Infisical or .env, then test it (docs/OPERATIONS.md C2–C3).
# NAME is the agent's name in loam (Settings → Agents), e.g. assistant; the token is stored as
# LOAM_TOKEN_ASSISTANT in /loam/agents (folder created if missing). It asks for the token without showing it,
# so it never lands in your shell history.
#
# Usage: scripts/token-store.sh [NAME] [--yes]
#   --yes   replace an existing token of that name without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
while [ $# -gt 0 ]; do
  case $1 in
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one name at a time"; name=$1 ;;
  esac
  shift
done
[ -n "$name" ] || ask name "The agent's name in loam (e.g. assistant)"
[[ $name =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$ ]] || fail "'$name' isn't a token name: letters, digits, - and _, at most 20"
var=LOAM_TOKEN_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')
need_secrets

ensure_folder "$SECRET_ROOT" agents
confirm_replace "$SECRET_ROOT/agents" "$var"
token=""
ask token "Paste the token for $name (it isn't shown)" hidden
# titan_: a token issued before the rename, which keeps working
[[ $token =~ ^(loam|titan)_[a-z0-9-]{1,20}_[A-Za-z0-9]{32}$ ]] || fail "that isn't a loam API token (loam_<name>_ and 32 letters or digits); nothing stored"
set_secret "$SECRET_ROOT/agents" "$var" "$token"
exec scripts/token-test.sh "$name"
