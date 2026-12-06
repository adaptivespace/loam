#!/usr/bin/env bash
# Test an API token stored with scripts/token-store.sh (docs/OPERATIONS.md C3): ask loam who the token is.
# Expected: OK with {"id":<agent id>,"principal":"<name>","scopes":[...]}. The token never appears on a command line.
#
# Usage: scripts/token-test.sh [NAME]
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
case ${1:-} in -h | --help) usage ;; -*) fail "unknown option: $1 (see $0 --help)" ;; *) name=${1:-} ;; esac
[ $# -le 1 ] || fail "one name at a time"
[ -n "$name" ] || ask name "The agent's name in loam (e.g. assistant)"
[[ $name =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,19}$ ]] || fail "'$name' isn't a token name: letters, digits, - and _, at most 20"
var=LOAM_TOKEN_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')
need curl
need_secrets
has_secret "$SECRET_ROOT/agents" "$var" || fail "there's no $var in $(where "$SECRET_ROOT/agents"); store it with scripts/token-store.sh $name"
need_url

# The header goes to curl on stdin (-H @-), so the token isn't in curl's arguments.
# shellcheck disable=SC2016
reply=$(unset "$var"; run_with_secrets "$SECRET_ROOT/agents" sh -c \
  'printf "Authorization: Bearer %s\n" "$(printenv "$1")" | curl -s -H @- -w "\n%{http_code}" --max-time 10 "$2/api/v1/me"' \
  sh "$var" "$URL" 2>/dev/null || true)
code=${reply##*$'\n'}
body=${reply%$'\n'*}
[ "$code" = 200 ] || fail "$URL/api/v1/me answered ${code:-nothing} with $var: ${body:-no body} (revoked, or a typo when it was stored?)"
ok "$var works: $body"
