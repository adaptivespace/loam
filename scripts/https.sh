#!/usr/bin/env bash
# How loam serves its site (docs/INSTALL.md "HTTPS"): stores LOAM_HTTPS, and with internal or auto the address
# as LOAM_PUBLIC_URL, where the scripts keep secrets (Infisical's /loam, or .env). loam moves to it at its next start
# (scripts/up.sh).
#   off       loam alone, on 127.0.0.1:8484: on this machine, or behind a reverse proxy of yours. Coming from internal or
#             auto, LOAM_PUBLIC_URL goes back from the https address to http://localhost:8484, or to <address>
#   internal  Caddy, in loam's container, serves https://<address> with a certificate from its own CA: a name or an
#             address on your network or tailnet, e.g. loam.local or 192.168.1.20. scripts/https-trust.sh then exports
#             the CA's root for your phone and your Mac to trust.
#   auto      the same with a certificate from Let's Encrypt, for a domain whose DNS points at this host, with ports 80
#             and 443 reachable from the internet: a public name, not an address or a .local, .localhost, .lan,
#             .internal or .home.arpa one (internal is for those)
# With internal or auto, Caddy needs ports 80 and 443: this writes compose.override.yml publishing them, if there's no
# override yet; one of yours stays as it is, and this says what to add to it. With off, it removes that file again, if
# it's still just what this wrote. loam behind a reverse proxy of yours (LOAM_TRUSTED_PROXY) stays off.
# Safe to run again: what's set already stays as it is.
#
# Usage: scripts/https.sh off|internal|auto [<address>]
#   <address>  internal or auto: the name or address, e.g. loam.example.com; by default LOAM_PUBLIC_URL when loam
#              is in that mode already, else it asks. off: where loam is reached now, e.g. https://loam.example.com
#              behind your proxy; by default http://localhost:8484
set -euo pipefail
. "$(dirname "$0")/lib.sh"

OVERRIDE=compose.override.yml
# PORTS and OURS are matched byte for byte against compose.override.yml as earlier versions wrote it, so they keep
# their wording: a change needs a way for the files written before it. The rename had one:
# scripts/rename-to-loam.sh rewrites titan's texts into these.
PORTS='    ports: ["80:80", "443:443"] # Caddy, in loam'"'"'s container, serves https (LOAM_HTTPS)'
OURS="# loam's wiring on this host, written by scripts/https.sh. Not in git (.gitignore); docker compose reads it by itself.
services:
  loam:
$PORTS"

case ${1:-} in -h | --help) usage ;; off | internal | auto) mode=$1 ;; *) fail "off, internal or auto (see $0 --help)" ;; esac
[ $# -le 2 ] || fail "a mode and an address at most (see $0 --help)"
need docker
need_secrets
was=$(secret_value "$SECRET_ROOT" LOAM_HTTPS 2>/dev/null) || was=off
url=""

if [ "$mode" = off ]; then
  if [ -n "${2:-}" ]; then
    url=${2%/}
    [[ $url =~ ^https?://[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]+)?$ ]] ||
      fail "'$2' isn't an address like http://localhost:8484 or https://loam.example.com (no path)"
  elif [ "$was" != off ] && [[ $(secret_value "$SECRET_ROOT" LOAM_PUBLIC_URL 2>/dev/null || true) == https://* ]]; then
    url=http://localhost:8484 # Caddy's address, which nothing answers any more
  fi
else
  if has_secret "$SECRET_ROOT" LOAM_TRUSTED_PROXY || grep -qs LOAM_TRUSTED_PROXY "$OVERRIDE"; then
    fail "loam is behind a reverse proxy of yours (LOAM_TRUSTED_PROXY is set): that proxy serves https, and LOAM_HTTPS stays off. Nothing was changed"
  fi
  for f in compose.override.yaml docker-compose.override.yml docker-compose.override.yaml; do
    [ ! -e "$f" ] || fail "$f is there: add Caddy's ports to it yourself, under services: loam:, the line
$PORTS
Then run this again"
  done
  address=${2:-}
  if [ -z "$address" ] && [ "$was" = "$mode" ]; then
    address=$(secret_value "$SECRET_ROOT" LOAM_PUBLIC_URL 2>/dev/null) || address=""
    if [ -n "$address" ]; then echo "loam's address, from LOAM_PUBLIC_URL: $address"; fi
  fi
  if [ -z "$address" ]; then
    [ -t 0 ] || fail "which name or address does loam serve? Name it (see $0 --help)"
    ask address "The name or address loam serves, e.g. loam.example.com or 192.168.1.20"
  fi
  host=${address#https://}
  host=${host%/}
  [[ $host =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]] ||
    fail "'$address' isn't a name or an address like loam.example.com or 192.168.1.20 (no http://, no port, no path)"
  if [ "$mode" = auto ]; then # what serve.py's site() refuses too
    lower=$(tr '[:upper:]' '[:lower:]' <<<"$host")
    if [[ $lower =~ ^[0-9.]+$ || $lower != *.* || $lower =~ \.(local|localhost|lan|internal|home\.arpa)$ ]]; then
      fail "$host is an address, or a name on your own network, which Let's Encrypt can't check: auto needs a public domain; use internal for it"
    fi
  fi
  url=https://$host
fi

step "Ports 80 and 443 in $OVERRIDE"
if [ "$mode" = off ]; then
  if [ "$(cat "$OVERRIDE" 2>/dev/null)" = "$OURS" ]; then
    rm "$OVERRIDE"
    echo "  Removed $OVERRIDE: it only published them."
  elif grep -qsF "$PORTS" "$OVERRIDE"; then
    echo "  $OVERRIDE still publishes them, and nothing answers there: remove its line for them if you like."
  else
    echo "  Not published; nothing to do."
  fi
elif grep -Eqs '^[^#]*[^0-9#]443:443([^0-9]|$)' "$OVERRIDE"; then # this line, or yours: quoted or not, not commented
  echo "  Published already."
elif [ -e "$OVERRIDE" ]; then
  fail "$OVERRIDE is yours: add Caddy's ports to it, under services: loam:, the line
$PORTS
Then run this again. Nothing was changed"
else
  printf '%s\n' "$OURS" >"$OVERRIDE"
  echo "  Wrote $OVERRIDE, which publishes them."
fi

step "Store the mode"
store() { # store <NAME> <value>: unless it's stored already
  if [ "$(secret_value "$SECRET_ROOT" "$1" 2>/dev/null || true)" = "$2" ]; then
    echo "  $1 is $2 already."
  else
    set_secret "$SECRET_ROOT" "$1" "$2"
  fi
}
store LOAM_HTTPS "$mode"
if [ -n "$url" ]; then store LOAM_PUBLIC_URL "$url"; fi
if [ "$mode" = off ]; then
  ok "LOAM_HTTPS is off: scripts/up.sh starts loam alone, at http://127.0.0.1:8484${url:+, and LOAM_PUBLIC_URL is $url}"
  exit 0
fi
next="scripts/up.sh starts loam at $url"
if [ "$mode" = internal ]; then next="$next; then scripts/https-trust.sh, for your devices to trust it"; fi
ok "LOAM_HTTPS is $mode for $url: $next"
