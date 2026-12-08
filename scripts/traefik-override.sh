#!/usr/bin/env bash
# Put loam behind Traefik (docs/INSTALL.md): write the reverse-proxy part of compose.override.yml, next to compose.yml,
# from the arguments. That's Traefik's labels for https://<host> (entry points websecure, with TLS, and web, redirected
# to HTTPS), Traefik's Docker network as loam's own (compose.yml's `default`), LOAM_PUBLIC_URL and LOAM_TRUSTED_PROXY,
# and no published port: loam is reached through Traefik only.
# An override file that's there already (scripts/keep-networks.sh's, say) is extended, not replaced: what it holds stays.
# Then it checks docker compose reads the files and keeps loam on every network it's on; if not, the file is put back
# as it was. It doesn't restart loam: the next deploy does. Safe to run again: with the part there already, nothing
# changes. Without arguments it prints this on stderr, changes nothing and exits 2.
#
# Usage: scripts/traefik-override.sh <host> <network> <trusted proxy>
#   <host>           where loam is reached, e.g. loam.example.com
#   <network>        the Docker network Traefik reaches loam on, e.g. edge
#   <trusted proxy>  Traefik's address on that network, the one it connects from: its container's name, a dot and the
#                    network's, e.g. traefik.edge (bare "traefik" may resolve to its address on another network). With
#                    Cloudflare in front of Traefik, add ,cloudflare (traefik.edge,cloudflare): loam then counts the
#                    visitor's address Cloudflare sends, and every request must come through Cloudflare
set -euo pipefail
. "$(dirname "$0")/lib.sh"

OVERRIDE=compose.override.yml
case ${1:-} in -h | --help) usage ;; esac
if [ $# = 0 ]; then # what --help says, on stderr, and nothing changed
  (usage) >&2
  _failed=1 # this FAILED line, not _on_exit's
  printf '%sFAILED: no arguments: give all three, as above; nothing changed%s\n' "$_red" "$_off" >&2
  exit 2
fi
[ $# = 3 ] || fail "three arguments (see $0 --help)"
need docker
host=$1 network=$2 proxy=$3
# They go into YAML (quoted, so that null or true stays a name) and Traefik's rule: letters, digits and . - (and _ in
# Docker's names) only
host_re='^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$' name_re='^[A-Za-z0-9][A-Za-z0-9_.-]*$'
[[ $host =~ $host_re ]] || fail "'$host' isn't a host name like loam.example.com"
[[ $network =~ $name_re ]] || fail "'$network' isn't a Docker network's name"
[[ ${proxy%,cloudflare} =~ $name_re && ${proxy%,cloudflare} != cloudflare ]] || fail "'$proxy' isn't an address like traefik.edge or traefik.edge,cloudflare"
docker network inspect "$network" >/dev/null 2>&1 || fail "there's no Docker network $network here; Traefik's network must exist first"

# Under services: loam:, and under the top-level networks:. LOAM_PUBLIC_URL is a default: one set elsewhere (.env,
# Infisical's /loam) still wins.
service=$(cat <<EOF
    # Behind Traefik at https://$host (scripts/traefik-override.sh): reached through it only, so no published port
    ports: !reset []
    environment:
      LOAM_PUBLIC_URL: "\${LOAM_PUBLIC_URL:-https://$host}"
      LOAM_TRUSTED_PROXY: "$proxy"
    labels:
      - "traefik.enable=true"
      - "traefik.docker.network=$network"
      - "traefik.http.routers.loam.rule=Host(\`$host\`)"
      - "traefik.http.routers.loam.entrypoints=websecure"
      - "traefik.http.routers.loam.tls=true"
      - "traefik.http.services.loam.loadbalancer.server.port=8484"
      - "traefik.http.routers.loam-http.rule=Host(\`$host\`)"
      - "traefik.http.routers.loam-http.entrypoints=web"
      - "traefik.http.routers.loam-http.middlewares=loam-https-redirect"
      - "traefik.http.middlewares.loam-https-redirect.redirectscheme.scheme=https"
      - "traefik.http.middlewares.loam-https-redirect.redirectscheme.permanent=true"
EOF
)
networks=$(cat <<EOF
  default: # loam's own network is Traefik's: Traefik's way in, and loam's way out
    name: "$network"
    external: true
EOF
)

for f in compose.override.yaml docker-compose.override.yml docker-compose.override.yaml; do
  [ ! -e "$f" ] || fail "$f is there already: this would write compose.override.yml, and docker compose would read that one instead of $f. Add Traefik's part to $f yourself: under services: loam:, the lines
$service
and under its top-level networks:
$networks"
done
if [ -e "$OVERRIDE" ]; then
  current=$(cat "$OVERRIDE")
  if [[ $current == *"$service"* && $current == *"$networks"* ]]; then
    ok "$OVERRIDE puts loam behind Traefik at https://$host already; nothing changed"
    exit 0
  fi
  if [[ $current == *traefik.* ]]; then
    fail "$OVERRIDE has Traefik's part already, and it differs from this one; this doesn't change it. Edit it there: under services: loam:, the lines
$service
and under its top-level networks:
$networks"
  fi
fi

after() { # after <key> <lines>: stdin with the lines after its first line of that key (`  loam`, say), and true; or
  # stdin as it is, and false, when there's none
  KEY=$1 LINES=$2 awk 'BEGIN { re = "^" ENVIRON["KEY"] ":[[:space:]]*(#.*)?$" }
    !done && $0 ~ re { print; print ENVIRON["LINES"]; done = 1; next } { print } END { exit !done }'
}

step "Write Traefik's part into $OVERRIDE"
echo "  https://$host, on the Docker network $network (loam's own, in place of the one compose would make), trusting $proxy; no published port."
tmp=$(mktemp "$OVERRIDE.XXXXXX") was=""
cleanup() { rm -f "$tmp" "$tmp.n" ${was:+"$was"}; }
if [ -e "$OVERRIDE" ]; then
  was=$(mktemp "$OVERRIDE.XXXXXX") # put back if compose can't use the new one
  cp "$OVERRIDE" "$was"
  # In services: under loam: when it's there; else a loam: of its own right under services:; else both, at the end.
  if grep -Eq '^services:[[:space:]]*(#.*)?$' "$OVERRIDE"; then
    after "  loam" "$service" <"$OVERRIDE" >"$tmp" || after services "  loam:
$service" <"$OVERRIDE" >"$tmp"
  else
    printf '%s\nservices:\n  loam:\n%s\n' "$(cat "$OVERRIDE")" "$service" >"$tmp"
  fi
  if grep -Eq '^networks:[[:space:]]*(#.*)?$' "$tmp"; then
    after networks "$networks" <"$tmp" >"$tmp.n"
  else
    printf '%s\nnetworks:\n%s\n' "$(cat "$tmp")" "$networks" >"$tmp.n"
  fi
  mv "$tmp.n" "$OVERRIDE"
  echo "  Extended the $OVERRIDE there was."
else
  printf '%s\nservices:\n  loam:\n%s\nnetworks:\n%s\n' \
    "# loam's wiring on this host. Not in git (.gitignore); docker compose reads it by itself. Yours to edit." \
    "$service" "$networks" >"$tmp"
  mv "$tmp" "$OVERRIDE"
  echo "  Wrote $OVERRIDE; there was none."
fi
put_back() { # put_back <why>
  if [ -n "$was" ]; then mv "$was" "$OVERRIDE"; else rm -f "$OVERRIDE"; fi
  fail "$1; $OVERRIDE is as it was"
}

step "docker compose reads it"
env_file
set_profiles
docker compose "${PROFILES[@]}" config --no-interpolate >/dev/null ||
  put_back "docker compose doesn't read the $OVERRIDE this wrote (error above: loam: has ports:, environment: or labels: there already, say, or docker compose is older than 2.24, which !reset needs). Add Traefik's part to it yourself: under services: loam:, the lines
$service
and under its top-level networks:
$networks
Then run this again"
echo "  It does."
if [ "$(state)" = running ]; then
  lost=$(networks_lost) || put_back "couldn't compare loam's networks with docker compose's config (error above)"
  [ -z "$lost" ] || put_back "with it, docker compose would take loam off $(tr '\n' ' ' <<<"$lost" | sed 's/ $//; s/ /, /g')"
  echo "  loam stays on every network it's on."
fi
ok "$OVERRIDE puts loam behind Traefik at https://$host; the next deploy (make deploy) applies it"
