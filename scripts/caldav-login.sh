#!/usr/bin/env bash
# Store the CalDAV login as CALDAV_USERNAME and CALDAV_PASSWORD in /loam/integrations (docs/OPERATIONS.md E3).
# The username is your Apple ID or Fastmail address; the password is the app password from E2 (not shown).
#
# Usage: scripts/caldav-login.sh [--yes]
#   --yes   replace a stored login without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need_secrets
ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" CALDAV_USERNAME CALDAV_PASSWORD
username=""
ask username "Username (your Apple ID or Fastmail email address)"
[[ $username =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]] || fail "'$username' isn't an email address; nothing stored"
password=""
ask password "App password from E2 (it isn't shown)" hidden
set_secret "$SECRET_ROOT/integrations" CALDAV_USERNAME "$username"
set_secret "$SECRET_ROOT/integrations" CALDAV_PASSWORD "$password"
ok "CalDAV login stored; continue in loam, Settings → Sources → Add (E3)"
