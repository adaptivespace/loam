#!/usr/bin/env bash
# Store a mailbox's login for loam as MAIL_<NAME>_USERNAME and MAIL_<NAME>_PASSWORD in /loam/integrations, where
# only loam reads it (docs/OPERATIONS.md I3), then make sure no agent can: the names an agent's own mail login used to have in
# /loam/agents (SMTP_PASS and the like, the send-email skill's) are removed after you confirm, and no secret left
# there may hold this password. It asks for the login and the password without showing the password. One login
# serves both IMAP and SMTP (the same at most hosts): reference it in all four of the account's secret fields.
#
# Renewing a login keeps the NAME chosen the first time: the account's secret fields name MAIL_<NAME>_*, and a new NAME
# stores secrets no account reads. With --yes it refuses a NAME that isn't stored yet while other mailboxes' are, and
# lists theirs (names only); without, it says so before it asks.
#
# Usage: scripts/mail-login.sh NAME [--yes]
#   NAME    the mailbox's short name, as its account's secret fields use it: MAIL_<NAME>_USERNAME and
#           MAIL_<NAME>_PASSWORD (e.g. assistant for assistant@, owner for yours; letters and digits)
#   --yes   replace a stored login and remove the old names from /loam/agents without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

LEGACY="SMTP_PASS SMTP_PASSWORD IMAP_PASS IMAP_PASSWORD MAIL_PASSWORD EMAIL_PASSWORD" # an agent's own mail login, as it was
name=""
while [ $# -gt 0 ]; do
  case $1 in
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one mailbox at a time"; name=$1 ;;
  esac
  shift
done
[ -n "$name" ] || fail "which mailbox? e.g. scripts/mail-login.sh assistant (see $0 --help)"
[[ $name =~ ^[A-Za-z][A-Za-z0-9]{0,29}$ ]] || fail "'$name' isn't a mailbox name: letters and digits, e.g. assistant"
upper=$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')
user_var=MAIL_${upper}_USERNAME
pass_var=MAIL_${upper}_PASSWORD
need_secrets

# The MAIL_<NAME>_PASSWORD names stored for loam, never a value; the caller's own environment doesn't count.
# shellcheck disable=SC2016 # expanded by the inner sh, inside run_with_secrets
others=$(
  for v in $(compgen -e); do [[ $v =~ ^MAIL_[A-Z0-9]+_PASSWORD$ ]] && unset "$v"; done
  run_with_secrets "$SECRET_ROOT/integrations" sh -c 'env | sed -n "s/^\(MAIL_[A-Z0-9]*_PASSWORD\)=.*/\1/p"' 2>/dev/null | grep -vx "$pass_var" | sort | tr '\n' ' '
) || true
if [ -n "$others" ] && ! has_secret "$SECRET_ROOT/integrations" "$pass_var"; then
  why="$pass_var isn't stored yet, but other mailboxes' are (${others% }): renewing a login keeps the NAME its account's secret fields use \
(Settings → Channels → the account), or the new secrets are read by nothing"
  [ "$YES" != 1 ] || fail "$why. For a new mailbox, run this without --yes"
  echo "Note: $why. Go on only for a new mailbox."
fi

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$user_var" "$pass_var"
username=""
ask username "The mailbox's login (usually its address)"
[[ $username =~ ^[^[:space:]]+$ ]] || fail "a login has no spaces; nothing stored"
password=""
ask password "Its password, the new one if you rotated it (I2; it isn't shown)" hidden
set_secret "$SECRET_ROOT/integrations" "$user_var" "$username"
set_secret "$SECRET_ROOT/integrations" "$pass_var" "$password"

step "Checking that no agent holds it ($SECRET_ROOT/agents)"
if ! has_folder "$SECRET_ROOT" agents; then
  ok "$user_var and $pass_var are stored in $(where "$SECRET_ROOT/integrations"), where only loam reads them; continue with I4"
  exit 0
fi
# Every variable of the folder's that holds this password, by name; the value goes in by environment, never shown.
# shellcheck disable=SC2016 # expanded by the inner sh, inside run_with_secrets
copies=$(MAIL_LOGIN_CHECK="$password" run_with_secrets "$SECRET_ROOT/agents" sh -c '
  for v in $(env | sed -n "s/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p"); do
    [ "$v" = MAIL_LOGIN_CHECK ] && continue
    [ "$(printenv "$v")" = "$MAIL_LOGIN_CHECK" ] && printf "%s " "$v"
  done; true' 2>/dev/null) || fail "infisical couldn't read $SECRET_ROOT/agents to check it"
old=""
for var in $LEGACY; do
  if has_secret "$SECRET_ROOT/agents" "$var"; then old="$old $var"; fi
done
if [ -n "$old" ]; then
  confirm "Remove${old} from $SECRET_ROOT/agents? An agent read its own mail login there; loam holds it now."
  for var in $old; do delete_secret "$SECRET_ROOT/agents" "$var"; done
fi
[ -z "$copies" ] || fail "$SECRET_ROOT/agents held this very password (${copies% }): an agent could read it, and any copy you can't see \
(another tool's credentials) still works. Rotate it at your mail host (I2), then run this again with the new one"
ok "$user_var and $pass_var are stored in $(where "$SECRET_ROOT/integrations"), and no agent holds the password; continue with I4"
