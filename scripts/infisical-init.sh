#!/usr/bin/env bash
# Keep loam's secrets in Infisical rather than in .env (docs/INSTALL.md, Secrets: .env or Infisical): links this checkout to the Infisical project that
# holds them by writing its id (no secret) into .infisical.yaml if that's there, else .infisical.json, which every CLI
# version reads, and creates the folder /loam if it's missing. From then on, the scripts read and store secrets there,
# and stop when the infisical CLI can't read them.
# Run it before scripts/first-start.sh, which moves a LOAM_TOTP_KEY that's in .env into Infisical.
# The project's id is in Infisical's web UI: the project → Settings → Project ID.
#
# Usage: scripts/infisical-init.sh [PROJECT_ID] [--yes]
#   PROJECT_ID  the project's id; asked for when it isn't given
#   --yes       replace a link to another project without asking
# A link that's there keeps all but its project id: its domain (the Infisical server the CLI talks to) and settings stay.
set -euo pipefail
. "$(dirname "$0")/lib.sh"

id=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$id" ] || fail "one project at a time"; id=$arg ;; esac
done
need infisical
[ -n "$id" ] || ask id "The Infisical project's id (Settings → Project ID)"
[[ $id =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || fail "'$id' isn't a project id (a UUID, as Infisical shows it)"

step "Infisical reads the project"
listed=$(infisical secrets folders get --env=prod --path=/ --projectId="$id" 2>&1) ||
  fail "infisical can't read the project $id: run 'infisical login' (or check the id), then this again. It said: $listed"
echo "  ok"

step "Link this checkout to the project"
current=$(infisical_project)
if config=$(infisical_config) && [ "$current" = "$id" ]; then
  echo "  $config names it already; kept as it is."
elif [ -n "$config" ]; then # the file the CLI reads: only its project id changes, so its domain and settings stay
  confirm "$config names the project ${current:-(none)}. Replace it with $id?"
  tmp=$(mktemp "$config.XXXXXX")
  cleanup() { rm -f "$tmp"; }
  case $config in
    *.yaml) key=secrets-management.project-id
      sed "s/^\([[:space:]]*project-id:\)\([[:space:]].*\)\{0,1\}$/\1 $id/" "$config" >"$tmp" ;;
    *) key=workspaceId
      sed "s/\"workspaceId\": *\"[^\"]*\"/\"workspaceId\": \"$id\"/" "$config" >"$tmp" ;;
  esac
  mv -f "$tmp" "$config"
  [ "$(infisical_project)" = "$id" ] || fail "couldn't find the project id in $config to replace; set $key in it to $id by hand"
  echo "  Wrote the project id into $config."
else # none yet: the legacy file, which every CLI version reads, as `infisical init` wrote it
  printf '{\n    "workspaceId": "%s",\n    "defaultEnvironment": "",\n    "gitBranchToEnvironmentMapping": null\n}' "$id" >.infisical.json
  echo "  Wrote .infisical.json."
fi

step "The folder $SECRET_ROOT"
SECRETS=infisical # linked, and the CLI reads it
ensure_folder / "${SECRET_ROOT#/}"
echo "  $SECRET_ROOT is there."
if _env_get LOAM_TOTP_KEY >/dev/null; then
  echo "LOAM_TOTP_KEY is in .env: run scripts/first-start.sh next, which moves it into Infisical. A new key would lock you out of TOTP and the held logins."
fi
others=0
if [ -f .env ]; then
  while _env_next; do [ "$_name" = LOAM_TOTP_KEY ] || others=1; done <.env
fi
if [ "$others" = 1 ]; then # the TOTP key alone has its own line above
  echo "Other secrets in .env still reach loam, but the scripts read and store them in Infisical now: store them again with their scripts, then remove them from .env."
fi
ok "this checkout keeps its secrets in Infisical, project $id, folder $SECRET_ROOT (env prod)"
