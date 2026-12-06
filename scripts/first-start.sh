#!/usr/bin/env bash
# The first local start (docs/INSTALL.md, Start it), on the Docker host:
#   1. check Docker answers (compose.yml needs no network or file of yours: it makes its own)
#   2. create LOAM_TOTP_KEY if it isn't there yet: in Infisical's /loam once scripts/infisical-init.sh linked this
#       checkout to it, else in .env; an existing key is never replaced (that would break your authenticator code),
#       and one in .env moves to Infisical when the checkout is linked to it now
#   3. start loam with the local port 127.0.0.1:8484 and print the setup link (scripts/setup-link.sh prints a fresh one)
#
# Usage: scripts/first-start.sh [--yes]
#   --yes   don't ask before recreating loam while it runs, with the local port
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker openssl

step "1. Docker"
docker info >/dev/null || fail "Docker doesn't answer (error above); start it, then run this again"
echo "  Docker answers."
# Step 3 starts loam from compose.yml alone, for its port: on a host with wiring of its own, that would take loam off it
for f in compose.override.yml compose.override.yaml docker-compose.override.yml docker-compose.override.yaml; do
  [ ! -e "$f" ] || fail "$f is there: this starts loam from compose.yml alone, without what that file gives it (a reverse proxy, your host's networks). scripts/up.sh starts it with it. Nothing was changed"
done
if [ -n "$(label_of "$CONTAINER" traefik.enable)$(label_of "$CONTAINER" traefik.docker.network)" ]; then
  fail "loam runs behind Traefik (its traefik.* labels): this would start it from compose.yml alone, without them. scripts/up.sh starts it as it runs, once compose.override.yml has them (docs/INSTALL.md, Behind your own reverse proxy). Nothing was changed"
fi

step "2. The TOTP key"
need_secrets
_env_stray LOAM_TOTP_KEY # a hand-edited line isn't read here, and a new key would win over it
if has_secret "$SECRET_ROOT" LOAM_TOTP_KEY; then
  if in_infisical && key=$(_env_get LOAM_TOTP_KEY) && [ "$key" != "$(secret_value "$SECRET_ROOT" LOAM_TOTP_KEY)" ]; then
    fail "Infisical's $SECRET_ROOT and .env each hold a LOAM_TOTP_KEY, and they differ; loam would start with Infisical's. Keep the one loam has been running with (your TOTP and held logins were made with it): to keep Infisical's, remove the LOAM_TOTP_KEY line from .env; to keep .env's, delete LOAM_TOTP_KEY in Infisical's $SECRET_ROOT. Then run this again"
  fi
  echo "  LOAM_TOTP_KEY is already in $(where "$SECRET_ROOT"); kept as it is."
elif in_infisical && key=$(_env_get LOAM_TOTP_KEY); then # moved, never made anew
  set_secret "$SECRET_ROOT" LOAM_TOTP_KEY "$key"
  _env_write LOAM_TOTP_KEY
  echo "  Moved LOAM_TOTP_KEY from .env to Infisical."
else
  set_secret "$SECRET_ROOT" LOAM_TOTP_KEY "$(openssl rand -base64 32 | tr '+/' '-_')"
fi

step "3. Start loam locally"
if [ "$(state)" = running ]; then
  echo "loam is running; this recreates it with the local port 127.0.0.1:8484 (your data stays)."
  confirm "Recreate it?"
fi
# compose.yml alone, which publishes the port: a compose.override.yml (behind a reverse proxy) may drop it
build_and_start compose_loam -f compose.yml
wait_healthy || fail "loam isn't healthy; its log is above"

echo
docker exec "$CONTAINER" loam setup-link || fail "loam runs, but made no setup link (error above): run scripts/setup-link.sh"
ok "loam runs at http://localhost:8484 (docs/INSTALL.md, First login)"
