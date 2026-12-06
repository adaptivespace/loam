#!/usr/bin/env bash
# Store the GitHub token of one vault (docs/OPERATIONS.md M1): loam clones the vault's repository, pulls what you push from
# Obsidian and pushes the notes changed in loam with it. Make a fine-grained personal access token, signed in to the
# GitHub account that owns the repository:
#   https://github.com/settings/personal-access-tokens/new
#   Repository access: Only select repositories → that one repository
#   Permissions → Repository → Contents: Read and write (Metadata: Read-only comes with it)
# This script asks for the token without showing it, checks it looks like one, stores it as VAULT_<NAME>_TOKEN in
# /loam/integrations (where loam reads secrets; folder created if missing) and reads it back. Then scripts/vault-add.sh TITLE URL.
#
# Usage: scripts/vault-token.sh [--yes] NAME
#   NAME    the vault, as scripts/vault-add.sh names its token: its title in lowercase, e.g. notes
#   --yes   replace a stored token without asking
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one vault at a time"; name=$arg ;; esac
done
[ -n "$name" ] || fail "which vault? e.g. scripts/vault-token.sh notes"
[[ $name =~ ^[a-z][a-z0-9-]{0,30}$ ]] || fail "a vault's name is lowercase letters, digits and -, like notes"
VAR=VAULT_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')_TOKEN
need_secrets
# Renewing keeps the name the source reads (Settings → Sources): a new one would store a secret nothing reads.
[ "$YES" != 1 ] || has_secret "$SECRET_ROOT/integrations" "$VAR" ||
  fail "nothing is stored as $VAR to replace: renew the name the source's secret reference uses (Settings → Sources), e.g. scripts/vault-token.sh work --yes; for a new one, run this without --yes"

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
token=""
ask token "Paste the fine-grained token for the $name vault's repository (it isn't shown)" hidden
[[ $token =~ ^github_pat_[A-Za-z0-9_]{50,120}$ ]] || fail "that doesn't look like a fine-grained GitHub token (github_pat_…); nothing stored"
set_secret "$SECRET_ROOT/integrations" "$VAR" "$token"
ok "$VAR is stored in $(where "$SECRET_ROOT/integrations"). Next: scripts/vault-add.sh with the vault's title and address (docs/OPERATIONS.md M2)"
