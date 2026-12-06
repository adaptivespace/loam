#!/usr/bin/env bash
# Connect a vault (docs/OPERATIONS.md M2): loam clones the repository under /data/vaults, syncs it every 5 minutes, and
# pushes the notes changed in loam as commits by "loam (…)". It reads and writes; no agent can reach it until you grant
# it one. Its token must be stored first: scripts/vault-token.sh NAME. Running it again changes the vault in place,
# the one with the same repository however its address is spelled (the host's case, a trailing / or .git).
#
# Usage: scripts/vault-add.sh [--yes] [options] TITLE [URL]
#   TITLE               its name in loam, e.g. Notes; its token is the one stored as the vault TITLE in lowercase
#   URL                 the repository's https address, as GitHub shows it under Code → HTTPS (asked when left out)
#   --token NAME        the token stored with scripts/vault-token.sh NAME instead: one token for two repositories
#   --tag TAG           the planner's tag that is its scope, e.g. personal (default: none)
#   --level LEVEL       its level (ADR 0066): standard, restricted or private (default: restricted for a new vault, and the
#                       level it has for one connected before). Here it takes no code (this shell is on loam's host); it's
#                       audited as Settings' change is
#   --hidden PATH       a path no agent is ever served (repeat for more). It's added to the vault's own: a run of this
#                       never removes one; Settings → Sources → TITLE does
#   --append-only PATH  a note a write may only add to the end of (repeat for more); added in the same way
#   --meetings          Granola's meetings are filed in it, one note each in Transcripts/ (docs/OPERATIONS.md O). It checks
#                       first that loam may push there. The repository must have a commit (e.g. a README) to be cloned
#   --yes               don't ask before connecting it
set -euo pipefail
. "$(dirname "$0")/lib.sh"

title="" url="" token="" tag="" level="" meetings=0
extra=()
while [ $# -gt 0 ]; do
  case $1 in
    -h | --help) usage ;;
    --yes | -y) YES=1 ;;
    --token | --tag | --level | --hidden | --append-only)
      [ -n "${2:-}" ] || fail "$1 needs a value (see $0 --help)"
      case $1 in --token) token=$2 ;; --tag) tag=$2 ;; --level) level=$2 ;; *) extra+=("$1" "$2") ;; esac
      shift
      ;;
    --meetings) meetings=1 ;;
    -*) fail "unknown option: $1 (see $0 --help)" ;;
    *) if [ -z "$title" ]; then title=$1; elif [ -z "$url" ]; then url=$1; else fail "one vault at a time"; fi ;;
  esac
  shift
done
[ -n "$title" ] || fail "which vault? e.g. $0 Notes https://github.com/you/notes.git (see $0 --help)"
case $level in "" | standard | restricted | private) ;; *) fail "'$level' isn't a level: standard, restricted or private" ;; esac
token=${token:-$(printf '%s' "$title" | tr '[:upper:]' '[:lower:]')}
[[ $token =~ ^[a-z][a-z0-9-]{0,30}$ ]] || fail "'$token' isn't a token's name (lowercase letters, digits and -): pass --token NAME, as stored with scripts/vault-token.sh NAME"
VAR=VAULT_$(printf '%s' "$token" | tr 'a-z-' 'A-Z_')_TOKEN
[ -n "$url" ] || ask url "The repository's https address, as GitHub shows it under Code → HTTPS"
[[ $url =~ ^https://[^/@[:space:]]+/[^[:space:]?#]+$ ]] || fail "that isn't an https address without a token in it; nothing changed"
need_secrets
has_secret "$SECRET_ROOT/integrations" "$VAR" || fail "$VAR isn't in $(where "$SECRET_ROOT/integrations") yet: run scripts/vault-token.sh $token first"
PAT_HINT="loam can't push to $url with $VAR: on github.com/settings/personal-access-tokens → that token → Edit, give it this repository and Contents: Read and write → Save, then run this again"
tagged=()
if [ -n "$tag" ]; then tagged=(--tag "$tag"); fi
levelled=()
if [ -n "$level" ]; then levelled=(--level "$level"); fi
need_running

filing=""
[ "$meetings" = 0 ] || filing=" Granola's meetings are filed in it."
step "Connecting the $title vault"
echo "$url, ${tag:+tag #$tag, }${level:-its level as it is (restricted when new)}, its token from $VAR.$filing loam clones it and syncs it every 5 minutes."
confirm "Go ahead?"
out=$(docker exec "$CONTAINER" loam integration add-vault "$title" --url "$url" ${tagged[@]+"${tagged[@]}"} --token-ref "$VAR" \
  ${levelled[@]+"${levelled[@]}"} ${extra[@]+"${extra[@]}"}) || {
  [ "$meetings" = 0 ] || echo "If GitHub refused it: $PAT_HINT" >&2
  fail "loam couldn't connect it (error above)"
}
id=$(printf '%s' "$out" | cut -f1) what=$(printf '%s' "$out" | cut -f2) source=$(printf '%s' "$out" | cut -f3)
if [ "$meetings" = 0 ]; then
  ok "$title is vault $id ($what): $source. Its first sync runs within a minute; Settings → Sources → $title shows it"
  exit 0
fi

step "Checking loam may write to it"
docker exec "$CONTAINER" loam integration check "$id" || fail "$PAT_HINT"
filed=$(docker exec "$CONTAINER" loam integration add-granola --vault "$id") || fail "loam couldn't point Granola's source at it (error above)"
ok "$title is vault $id ($what): $source. Granola's meetings are filed in $(printf '%s' "$filed" | cut -f4)/ once loam holds the Granola login: scripts/granola-login.sh"
