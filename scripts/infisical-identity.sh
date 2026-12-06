#!/usr/bin/env bash
# Give loam its read-only Infisical identity (docs/OPERATIONS.md D1), on the Docker host:
#   D1.1  create the folder /loam/integrations if it's missing
#   D1.5  store INFISICAL_CLIENT_ID and INFISICAL_CLIENT_SECRET (from the web UI steps D1.2–D1.4, asked for
#         here; the secret isn't shown) and INFISICAL_PROJECT_ID (taken from .infisical.yaml or .json) in /loam
#   D1.6  find the Infisical container on a Docker network loam is on; set INFISICAL_URL only if it isn't "infisical"
# Afterwards run scripts/up.sh (D4) so loam starts with them.
#
# Usage: scripts/infisical-identity.sh [--yes]
#   --yes   replace values that are already stored without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; --yes | -y) YES=1 ;; "") ;; *) fail "unknown argument: $1 (see $0 --help)" ;; esac
need docker
need_infisical
project=$(infisical_project)
[[ $project =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || fail "no project id in $(infisical_config); run scripts/infisical-init.sh"

step "D1.1 Folder $SECRET_ROOT/integrations"
ensure_folder "$SECRET_ROOT" integrations
echo "  ok"

step "D1.5 The identity's credentials in $SECRET_ROOT"
confirm_replace "$SECRET_ROOT" INFISICAL_CLIENT_ID INFISICAL_CLIENT_SECRET INFISICAL_PROJECT_ID
client_id="" client_secret=""
ask client_id "Client ID of the identity 'loam' (D1.3)"
ask client_secret "Client Secret (D1.3; it isn't shown)" hidden
[[ $client_id =~ ^[^[:space:]]+$ ]] || fail "the Client ID has spaces in it; copy it again"
[[ $client_secret =~ ^[^[:space:]]+$ ]] || fail "the Client Secret has spaces in it; copy it again"
set_secret "$SECRET_ROOT" INFISICAL_CLIENT_ID "$client_id"
set_secret "$SECRET_ROOT" INFISICAL_CLIENT_SECRET "$client_secret"
set_secret "$SECRET_ROOT" INFISICAL_PROJECT_ID "$project"

step "D1.6 Where loam finds Infisical"
# shellcheck disable=SC2016 # a Go template, not shell
networks=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$CONTAINER") ||
  fail "there's no $CONTAINER container to find Infisical from; start loam first (scripts/up.sh)"
names=$(while IFS= read -r n; do
  if [ -n "$n" ]; then docker ps --filter "network=$n" --format '{{.Names}}'; fi
done <<<"$networks" | sort -u | grep -i infisical || true)
on=$(tr '\n' ' ' <<<"$networks" | sed 's/ *$//; s/ /, /g')
case $(printf '%s' "$names" | grep -c . || true) in
  0) fail "no Infisical container on a network loam is on ($on); join Infisical to one of them in its compose file (or loam to Infisical's in compose.override.yml) and start it again" ;;
  1) ;;
  *) fail "more than one Infisical container on the networks loam is on: $(echo "$names" | tr '\n' ' ')" ;;
esac
if [ "$names" = infisical ]; then
  echo "  the container is called infisical: loam's default http://infisical:8080 works"
else
  confirm_replace "$SECRET_ROOT" INFISICAL_URL
  set_secret "$SECRET_ROOT" INFISICAL_URL "http://$names:8080"
fi
ok "loam's Infisical identity is stored; run scripts/up.sh (D4) so loam picks it up"
