#!/usr/bin/env bash
# Sign loam in to Microsoft for an Outlook.com account (docs/OPERATIONS.md I8). Outlook.com takes no passwords over IMAP and
# SMTP, only OAuth2, so loam does the sign-in itself, with Microsoft's device code flow: it prints an address and a
# code; open the address in any browser, sign in as the account's address and enter the code. loam keeps the login in
# its own database, encrypted with LOAM_TOTP_KEY, and refreshes it on its own from then on. Nothing secret is shown.
# Then it checks IMAP and SMTP with it. Add the account first (Settings → Channels → Add, sign-in Microsoft); with more
# than one, it lists them and asks which. Run it again whenever the account says the Microsoft sign-in stopped working:
# it replaces the login and keeps every message.
#
# Usage: scripts/outlook-mail-login.sh [ID] [--yes]
#   ID      the account's id, the number at the end of its page address (asked when there's more than one)
#   --yes   replace a login loam holds without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

id=""
while [ $# -gt 0 ]; do
  case $1 in
    --yes | -y) YES=1 ;;
    -h | --help) usage ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) [ -z "$id" ] || fail "one account at a time"; id=$1 ;;
  esac
  shift
done
need_running
[ -t 0 ] || fail "the sign-in waits for you to enter a code in a browser: run it in a terminal"

list=$(docker exec "$CONTAINER" loam outlook-mail-login --list) || fail "loam couldn't list the accounts (error above)"
[ -n "$list" ] || fail "loam has no Outlook.com account yet: add it in Settings → Channels → Add, sign-in Microsoft (docs/OPERATIONS.md I8)"
ids=$(printf '%s\n' "$list" | cut -f1)
if [ -z "$id" ]; then
  printf '%s\n' "$list"
  if [ "$(printf '%s\n' "$ids" | wc -l | tr -d ' ')" = 1 ]; then id=$ids; else ask id "Which id"; fi
fi
if ! [[ $id =~ ^[0-9]+$ ]] || ! printf '%s\n' "$ids" | grep -qx "$id"; then fail "there's no Outlook.com account $id (they are: $(printf '%s\n' "$ids" | paste -sd ' ' -))"; fi

step "Signing in account $id to Microsoft"
echo "loam prints an address and a code: open the address in any browser, sign in as the account's address and enter the"
echo "code within 15 minutes. The script goes on by itself once you have, then checks IMAP and SMTP with the login."
if docker exec "$CONTAINER" loam outlook-mail-login "$id" --check >/dev/null 2>&1; then
  confirm "loam holds a Microsoft login for account $id already. Sign in again and replace it? Its messages stay."
fi
docker exec -it "$CONTAINER" loam outlook-mail-login "$id" || fail "the sign-in didn't complete (the reason is above); nothing was replaced"
held=$(docker exec "$CONTAINER" loam outlook-mail-login "$id" --check) || fail "loam says it signed in, but holds no login; its log says why"

step "Checking IMAP and SMTP with it"
docker exec "$CONTAINER" loam integration check "$id" || fail "Outlook.com refused the login (above): is IMAP on in Outlook.com's settings (docs/OPERATIONS.md I8)? Then run this again"
ok "Signed in as $(printf '%s' "$held" | cut -f1): loam holds account $id's Microsoft login and refreshes it itself; IMAP and SMTP took it"
