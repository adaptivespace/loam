#!/usr/bin/env bash
# Store a Mattermost account's token for loam as MATTERMOST_<NAME>_TOKEN in /loam/integrations, where only loam
# reads it (docs/OPERATIONS.md Q1), then make sure no agent can: the names the mattermost skill read a token by in
# /loam/agents (mattermost_pat, MATTERMOST_PAT) are removed after you confirm, and a token an agent can read there is
# refused. So make a new one for loam and revoke the one the skill had, in Mattermost:
#   a bot (an agent's): System Console → Integrations → Bot Accounts → the bot → Create New Token
#   your own: Profile → Security → Personal Access Tokens → Create Token
# It asks for the token without showing it, checks it looks like one (26 letters and digits) and reads it back.
#
# Usage: scripts/mattermost-token.sh NAME [--yes]
#   NAME    whose account: assistant for the assistant's bot, owner for your own (letters and digits)
#   --yes   replace a stored token and remove the old names from /loam/agents without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

LEGACY="mattermost_pat MATTERMOST_PAT" # the mattermost skill's token, as an agent read it
name=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one account at a time"; name=$arg ;; esac
done
[ -n "$name" ] || fail "whose account? e.g. scripts/mattermost-token.sh assistant (see $0 --help)"
[[ $name =~ ^[A-Za-z][A-Za-z0-9]{0,29}$ ]] || fail "'$name' isn't an account name: letters and digits, e.g. assistant"
VAR=MATTERMOST_$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')_TOKEN
need_secrets

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
token=""
ask token "Paste the new Mattermost token for $name (it isn't shown)" hidden
[[ $token =~ ^[a-z0-9]{26}$ ]] || fail "that doesn't look like a Mattermost token (26 lowercase letters and digits); nothing stored"

step "Checking that no agent holds it ($SECRET_ROOT/agents)"
old=""
if has_folder "$SECRET_ROOT" agents; then
  # Every variable of the folder's that holds this token, by name; the value goes in by environment, never shown.
  # shellcheck disable=SC2016 # expanded by the inner sh, inside run_with_secrets
  copies=$(MATTERMOST_TOKEN_CHECK="$token" run_with_secrets "$SECRET_ROOT/agents" sh -c '
    for v in $(env | sed -n "s/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p"); do
      [ "$v" = MATTERMOST_TOKEN_CHECK ] && continue
      [ "$(printenv "$v")" = "$MATTERMOST_TOKEN_CHECK" ] && printf "%s " "$v"
    done; true' 2>/dev/null) || fail "infisical couldn't read $SECRET_ROOT/agents to check it"
  [ -z "$copies" ] || fail "$SECRET_ROOT/agents holds this very token (${copies% }): an agent could read it. Make a new one in Mattermost \
(see $0 --help), revoke this one, then run this again; nothing stored"
  for var in $LEGACY; do
    if has_secret "$SECRET_ROOT/agents" "$var"; then old="$old $var"; fi
  done
fi
echo "No agent can read it."
set_secret "$SECRET_ROOT/integrations" "$VAR" "$token"

if [ -n "$old" ]; then
  step "Removing the mattermost skill's token from $SECRET_ROOT/agents"
  for var in $old; do echo "Remove  $var from $SECRET_ROOT/agents (the mattermost skill's token)"; done # named, --yes or not
  confirm "Remove${old} from $SECRET_ROOT/agents? An agent read its Mattermost token there; loam holds one now."
  for var in $old; do delete_secret "$SECRET_ROOT/agents" "$var"; done
fi
ok "$VAR is stored in $(where "$SECRET_ROOT/integrations"), and no agent holds a Mattermost token; continue with scripts/mattermost-account.sh for $(printf '%s' "$name" | tr '[:upper:]' '[:lower:]'), with your server's --url (docs/OPERATIONS.md Q2)"
