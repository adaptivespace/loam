#!/usr/bin/env bash
# Check loam from outside (docs/OPERATIONS.md B3): at the public URL /health answers 200 and both APIs 401, and a share link
# loam doesn't know answers its 404 with the share page's headers (J4). Then it shows the last failed logins with the
# IP loam counted, for the lockout check from your phone. The share pages' stylesheet, as Cloudflare serves it at the
# address the 404 links, must be the one that address names (its hash): Cloudflare keys its cache on the query string.
#
# Usage: scripts/check-live.sh
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need curl
need_running
need_url

step "Check $URL"
check_public || fail "$URL doesn't answer as expected (your reverse proxy's or tunnel's hostname?)"

step "Check share links at $URL/s/ (ADR 0015): loam's 404, no script, noindex, no-store, through Cloudflare"
share=$(curl -s -D - --max-time 10 "$URL/s/check-live" | tr -d '\r' || true)  # its headers, then the page
for want in "HTTP/[0-9.]+ 404" "content-security-policy: default-src 'none';" "x-robots-tag: noindex" "cache-control: private, no-store"; do
  grep -qiE "^$want" <<<"$share" || fail "$URL/s/ doesn't answer as loam's share page does (no \"$want\"): an older version of loam, or the proxy changed it"
done
echo "  /s/… → 404 with the share page's headers"
css=$(grep -oE '/s/share\.css\?v=[0-9a-f]{12}' <<<"$share" | head -n 1 || true)
[ -n "$css" ] || fail "$URL/s/ links no stylesheet by its hash: an older version of loam"
served=$(curl -sf --max-time 10 "$URL$css" | sha256_of /dev/stdin | cut -c1-12) || fail "$URL$css doesn't answer"
[ "$served" = "${css##*=}" ] || fail "$URL$css serves another stylesheet ($served): Cloudflare ignores the query string? (Caching → Cache Level: Standard)"
echo "  $css → that stylesheet"

step "Last failed logins: ip= must be the phone's public IP, not a 192.168.x.x or 172.x Docker address"
logins=$(docker logs "$CONTAINER" 2>&1 | grep -E 'Login (failed|refused)' | tail -n 3 || true)
echo "${logins:-none since loam started}"
ok "$URL answers as expected"
