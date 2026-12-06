#!/usr/bin/env bash
# Hands CI the personal check's terms: sets this repository's Actions secret PERSONAL_TERMS from your terms file,
# which stays outside the repository, and then its variable PERSONAL_CHECK to `required`, so
# .github/workflows/personal.yml runs scripts/personal-check.sh on every pull request and fails, rather than skips, if
# the secret is ever gone. The file goes to gh on its input, never on the command line or the screen; it says only how
# many terms. Run it once the check passes on main. Needs gh logged in as an admin of the repository. Safe
# to run again: it replaces the secret with the file as it is now.
#
# Usage: scripts/personal-terms-secret.sh <terms file>
#   <terms file>  one term a line, kept outside the repository
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") fail "which terms file? (see $0 --help)" ;; esac
[ $# = 1 ] || fail "one terms file (see $0 --help)"
need gh
file=$(abspath "$1")
[ -f "$file" ] || fail "there's no terms file there"
[ -r "$file" ] || fail "can't read the terms file"
count=$(grep -c '[^[:space:]]' "$file" || true)
[ "$count" -gt 0 ] || fail "the terms file has no term in it; nothing was set"
repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner) || fail "gh can't read this repository (error above); run 'gh auth login'"

step "Set the Actions secret PERSONAL_TERMS of $repo, then its variable PERSONAL_CHECK=required"
echo "  From the terms file: $count terms. GitHub keeps them encrypted; only a workflow run reads them, and a fork's gets none."
gh secret set PERSONAL_TERMS --app actions --repo "$repo" <"$file" ||
  fail "gh couldn't set PERSONAL_TERMS (error above): it takes an admin of $repo; nothing was changed"
gh variable set PERSONAL_CHECK --body required --repo "$repo" ||
  fail "PERSONAL_TERMS is set, but gh couldn't set the variable PERSONAL_CHECK (error above); run this again"
ok "PERSONAL_TERMS holds your $count terms, and the check is required; each pull request's next push runs it (.github/workflows/personal.yml)"
