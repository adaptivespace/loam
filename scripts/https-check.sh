#!/usr/bin/env bash
# Check HTTPS built in on this host:
#   1. the image: loam:local grew by 50 MiB at most over loam:previous, the one scripts/deploy.sh kept (skipped
#      without one)
#   2. with LOAM_HTTPS internal or auto: http:// redirects to https://, and https:// answers /health with a certificate
#      this machine trusts (internal: Caddy's own CA, scripts/https-trust.sh), with HSTS in auto only, and with no Server
#      or Via header of Caddy's
#   3. with --restarts: it kills Caddy (internal or auto) and then uvicorn in loam's container, and each time Docker must
#      restart loam and it must become healthy again. loam is down for a moment each time, so it asks first.
# Safe to run again: it changes nothing but those restarts.
#
# Usage: scripts/https-check.sh [--restarts] [--yes]
#   --restarts  also the kills in 3.
#   --yes       don't ask before them
set -euo pipefail
. "$(dirname "$0")/lib.sh"

restarts=0
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --restarts) restarts=1 ;; --yes | -y) YES=1 ;; *) fail "unknown argument: $arg (see $0 --help)" ;; esac
done
need curl
need_running
mode=$(https_mode)

# staff-engineer: step 1 means something only on the first deploy after HTTPS came in (ADR 0042), when loam:previous is the image without
# Caddy. Delete it (and its line in the usage above) once the owner's instance has run it after the update that brought Caddy.
step "1. The image"
if docker image inspect loam:previous >/dev/null 2>&1; then
  now=$(docker image inspect -f '{{.Size}}' loam:local) before=$(docker image inspect -f '{{.Size}}' loam:previous)
  echo "  loam:local is $((now / 1000000)) MB, loam:previous $((before / 1000000)) MB: $(((now - before) / 1000000)) MB more."
  [ $((now - before)) -le $((50 * 1024 * 1024)) ] || fail "loam:local grew by more than 50 MiB (52 MB)"
else
  echo "  Skipped: there's no loam:previous to compare with (scripts/deploy.sh keeps one)."
fi

step "2. HTTPS (LOAM_HTTPS=$mode)"
if [ "$mode" = off ]; then
  echo "  Skipped: loam serves http on 127.0.0.1:8484 itself, and any https in front of it is yours."
else
  need_url
  host=${URL#https://}
  redirect=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' --max-time 10 "http://$host/health" || true)
  [ "$redirect" = "308 $URL/health" ] || fail "http://$host/health answers \"$redirect\", not 308 to $URL/health"
  echo "  http://$host/health → 308 $URL/health"
  headers=$(loam_curl -sS -D - -o /dev/null --max-time 10 "$URL/health" | tr -d '\r') ||
    fail "$URL/health doesn't answer with a certificate this machine trusts (error above)"
  grep -q '^HTTP/[0-9.]* 200' <<<"$headers" || fail "$URL/health doesn't answer 200: $(head -n 1 <<<"$headers")"
  echo "  $URL/health → 200, with a certificate this machine trusts"
  hsts=$(grep -i '^strict-transport-security:' <<<"$headers" || true)
  if [ "$mode" = auto ]; then
    [ -n "$hsts" ] || fail "$URL sends no Strict-Transport-Security header"
    echo "  $hsts"
  else
    [ -z "$hsts" ] || fail "$URL sends $hsts, which only auto should"
    echo "  No Strict-Transport-Security, as internal should."
  fi
  ! grep -iE '^(server|via):' <<<"$headers" || fail "$URL sends Caddy's own header (above)"
  echo "  No Server or Via header."
fi

if [ "$restarts" = 0 ]; then
  ok "loam serves as it should with LOAM_HTTPS=$mode; scripts/https-check.sh --restarts checks its restarts too"
  exit 0
fi

step "3. Restarts"
processes=uvicorn
if [ "$mode" != off ]; then processes="caddy uvicorn"; fi
confirm "This kills $processes in loam's container, one at a time, and loam is down until Docker has restarted it. Go on?"
for process in $processes; do
  count=$(docker inspect -f '{{.RestartCount}}' "$CONTAINER")
  # PID 1 ignores SIGKILL from inside its container, so uvicorn alone (off) gets SIGTERM, which ends it too
  docker exec "$CONTAINER" sh -c 'n=0
    for p in /proc/[0-9]*; do
      [ "$(cat "$p/comm" 2>/dev/null)" = "$1" ] || continue
      if [ "${p#/proc/}" = 1 ]; then kill -TERM 1; else kill -KILL "${p#/proc/}"; fi
      n=$((n + 1))
    done
    [ "$n" -gt 0 ]' sh "$process" || fail "there's no $process in loam's container"
  echo "  Killed $process."
  waited=0
  until [ "$(docker inspect -f '{{.RestartCount}}' "$CONTAINER")" -gt "$count" ]; do
    [ "$waited" -lt 60 ] || fail "Docker didn't restart loam within 60 s of $process's end"
    sleep 1
    waited=$((waited + 1))
  done
  echo "  Docker restarted loam."
  wait_healthy || fail "loam didn't come back healthy after $process's end (log above)"
done
ok "loam serves as it should with LOAM_HTTPS=$mode, and Docker restarts it when ${processes// / or } stops"
