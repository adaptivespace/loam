#!/usr/bin/env bash
# Store a GitHub account's token for loam (docs/OPERATIONS.md R1). loam reads the account's repositories over
# GitHub's API with it; no agent and no runner ever sees it. One token per account, each in a secret of its own, so
# revoking one stops only that account. Make a fine-grained personal access token, signed in to that account:
#   https://github.com/settings/personal-access-tokens/new
#   Resource owner: the account, or the organization whose repositories it reads
#   Repository access: Only select repositories → the ones loam may read (or All repositories)
#   Permissions → Repository permissions, each Read-only: Issues, Pull requests, Actions and Commit statuses (Actions
#     and Commit statuses are CI), and Contents for files. Metadata: Read-only comes with them. The token is the one
#     control of what agents may do: for an agent that writes as you, Read and write on what it should write
#     (Issues and Pull requests for comments and reviews); every write still waits for you in Approvals. Leave out
#     Contents: Read and write (commits, merges) and Administration unless agents should have them, and never Webhooks
#     or Variables. Edited later on github.com, the token keeps its value: nothing to store again.
# This script asks which account (its name on GitHub, as in github.com/NAME) when you don't name it, then for the token
# without showing it, checks it looks like a fine-grained one, stores it as GITHUB_<NAME>_TOKEN in /loam/integrations
# (where loam reads secrets; folder created if missing) and reads it back. Then add the account in loam: Settings →
# Sources → Add → GitHub, with that secret's name.
#
# Usage: scripts/github-token.sh [--yes] [NAME]
#   NAME    the GitHub account, e.g. octo-owner; asked for when left out
#   --yes   replace a stored token without asking (a renewed token: Settings keeps reading the same name)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

name=""
for arg in "$@"; do
  case $arg in -h | --help) usage ;; --yes | -y) YES=1 ;; -*) fail "unknown option: $arg (see $0 --help)" ;;
    *) [ -z "$name" ] || fail "one account at a time"; name=$arg ;; esac
done
[ -n "$name" ] || ask name "Which GitHub account is the token for? Its name, as in github.com/NAME"
name=${name#@}
[[ ${#name} -le 39 && $name =~ ^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$ ]] ||
  fail "'$name' isn't a GitHub account's name: letters, digits and single hyphens, at most 39"
VAR=GITHUB_$(printf '%s' "$name" | tr 'a-z-' 'A-Z_')_TOKEN
need_secrets
# Renewing keeps the name the account reads (Settings → Sources): a new one would store a secret nothing reads.
[ "$YES" != 1 ] || has_secret "$SECRET_ROOT/integrations" "$VAR" ||
  fail "nothing is stored as $VAR to replace: for a new account run this without --yes"

ensure_folder "$SECRET_ROOT" integrations
confirm_replace "$SECRET_ROOT/integrations" "$VAR"
token=""
ask token "Paste $name's fine-grained token (it isn't shown)" hidden
[[ $token =~ ^github_pat_[A-Za-z0-9_]{50,120}$ ]] || fail "that doesn't look like a fine-grained GitHub token (github_pat_…); nothing stored"
set_secret "$SECRET_ROOT/integrations" "$VAR" "$token"
ok "$VAR is stored in $(where "$SECRET_ROOT/integrations"). Next: loam → Settings → Sources → Add → GitHub, account $name, secret $VAR (docs/OPERATIONS.md R2)"
