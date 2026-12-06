#!/usr/bin/env bash
# Store an Outlook calendar's ICS link in /loam/integrations (docs/OPERATIONS.md D3, and F after a leaked link): as
# OUTLOOK_ICS_URL, or with a NAME as OUTLOOK_<NAME>_ICS_URL, for a second calendar or to renew one stored under that name.
# It asks for the link without showing it: the link is the password to your calendar.
# loam reads it at the next sync; no restart needed.
#
# Usage: scripts/outlook-link.sh [--yes] [NAME]
#   NAME    lowercase letters, digits and -, e.g. team: stored as OUTLOOK_TEAM_ICS_URL
#   --yes   replace a stored link without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one calendar at a time"; name=$arg ;; esac
done
VAR=OUTLOOK_ICS_URL
if [ -n "$name" ]; then
  [[ $name =~ ^[a-z][a-z0-9-]{0,30}$ ]] || fail "a calendar's name is lowercase letters, digits and -, like team"
  VAR=OUTLOOK_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')_ICS_URL
fi
need_secrets
# Renewing keeps the name the source reads (Settings → Sources): a new one would store a secret nothing reads.
[ "$YES" != 1 ] || has_secret "$SECRET_ROOT/integrations" "$VAR" ||
  fail "nothing is stored as $VAR to replace: renew the name the source's secret reference uses (Settings → Sources), e.g. scripts/outlook-link.sh work --yes; for a new one, run this without --yes"
ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
link=""
ask link "The ICS link from Outlook (D2; it isn't shown)" hidden
[[ $link =~ ^https://[^[:space:]]+\.ics$ ]] || fail "that isn't an ICS link: it starts with https:// and ends in .ics (not the .html one); nothing stored"
set_secret "$SECRET_ROOT/integrations" "$VAR" "$link"
ok "$VAR stored; in loam, Settings → Sources → Sync now picks it up"
