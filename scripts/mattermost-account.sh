#!/usr/bin/env bash
# Connect an agent's own Mattermost bot account in loam (docs/OPERATIONS.md Q2), or bring it up to date. loam reads the
# bot's direct messages every minute (channels too, once you tick them on the account's page) and posts for the agent,
# only through its gateway's rules; the agent never holds the token. It adds the account, tests it, finds its channels,
# switches it on, makes your own Mattermost user one of your addresses there (a post of yours is then from you, and
# only that wakes the agent), and grants the agent Send on it. It asks for your username. Its token must be stored
# first: scripts/mattermost-token.sh NAME.
#
# Usage: scripts/mattermost-account.sh [--yes] --url SERVER NAME
#   --url SERVER  your Mattermost server, e.g. https://mattermost.example.com (default: $MATTERMOST_URL)
#   NAME          the agent whose bot it is, as loam names it, e.g. assistant
#   --yes         don't ask before connecting it
set -euo pipefail
. "$(dirname "$0")/lib.sh"

SERVER=${MATTERMOST_URL:-}
name=""
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --yes | -y) YES=1 ;;
    --url) [ -n "${2:-}" ] || fail "--url needs your server's address"; SERVER=$2; shift ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one agent at a time"; name=$1 ;;
  esac
  shift
done
[ -n "$name" ] || fail "whose bot? e.g. scripts/mattermost-account.sh --url https://mattermost.example.com assistant (see $0 --help)"
[[ $name =~ ^[A-Za-z][A-Za-z0-9]{0,29}$ ]] || fail "'$name' isn't an agent's name: letters and digits, e.g. assistant"
[[ $SERVER =~ ^https?://[^/[:space:]]+ ]] || fail "which server? --url https://mattermost.example.com, your Mattermost's address (see $0 --help)"
VAR=MATTERMOST_$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')_TOKEN
need_secrets
has_secret "$SECRET_ROOT/integrations" "$VAR" || fail "$VAR isn't in $(where "$SECRET_ROOT/integrations") yet: run scripts/mattermost-token.sh $name first"
need_running

you=""
ask you "Your own Mattermost username, as in @you"
you=${you#@}
[[ $you =~ ^[A-Za-z][A-Za-z0-9._-]{0,63}$ ]] || fail "'$you' isn't a Mattermost username: a letter, then letters, digits, '.', '_' and '-'"

step "Connecting $name's Mattermost account"
echo "$SERVER, its token from $VAR. You are @$you there: your posts to $name are from you. $name may send from it."
confirm "Go ahead?"
out=$(docker exec "$CONTAINER" loam integration add-mattermost "$name" --url "$SERVER" --token-ref "$VAR" --you "$you") ||
  fail "loam couldn't connect it (the reason is above)"
id=$(printf '%s' "$out" | cut -f1) what=$(printf '%s' "$out" | cut -f2) found=$(printf '%s' "$out" | cut -f3)
ok "$name's Mattermost account is account $id ($what): $found. Its first sync runs within a minute; write @$name a direct message to try it (docs/OPERATIONS.md Q3)"
