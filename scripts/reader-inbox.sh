#!/usr/bin/env bash
# Store the password of the Reader's own mailbox (docs/OPERATIONS.md J5): a mailbox used for nothing else, whose every mail
# becomes a document in loam's Reader and is then deleted. It asks for the password (or the app password your mail
# host made for it) without showing it, and stores it as READER_INBOX_PASSWORD in /loam/integrations, where only
# loam reads it (folder created if missing); with .env, loam reads it once scripts/up.sh restarted it. Then set the
# mailbox up in loam → the Reader's settings: its server, user and folder, and the secret READER_INBOX_PASSWORD.
#
# Usage: scripts/reader-inbox.sh [--yes]
#   --yes   replace a stored password without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

VAR=READER_INBOX_PASSWORD
case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_secrets

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
password=""
ask password "The Reader's mailbox password, or an app password for it (it isn't shown)" hidden
set_secret "$SECRET_ROOT/integrations" "$VAR" "$password"
if in_infisical; then
  ok "$VAR is stored in $(where "$SECRET_ROOT/integrations"). Next: loam → the Reader's settings, secret $VAR (docs/OPERATIONS.md J5)"
else # loam reads .env when it starts
  ok "$VAR is stored in .env. Next: scripts/up.sh, so loam reads it; then loam → the Reader's settings, secret $VAR (docs/OPERATIONS.md J5)"
fi
