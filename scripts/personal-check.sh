#!/usr/bin/env bash
# Does anything personal ship? Looks for each term of a terms file in the tracked tree: in every tracked file's
# text (binary ones too) and in the paths themselves, case-insensitively and as whole words (git grep -w: a term isn't
# found inside a longer word). The terms file lives outside the repository, one term a line (blank lines, and blanks
# around a term, don't count). Its output never holds a term or a line that holds one, as CI's log is public: each
# place is `<file>:<line>` and the number of the term's line in the terms file, and a path that holds a term shows it
# as ***. It runs in a UTF-8 locale, so a term with a letter like ü is found, and masked, in any case. Changes nothing;
# safe to run again. Ends with OK when the tree holds none of them, or with FAILED and how many places do.
#
# Usage: scripts/personal-check.sh <terms file>
#   <terms file>  the terms, a file kept outside the repository; CI hands it the PERSONAL_TERMS secret
#                 (scripts/personal-terms-secret.sh sets it)
set -euo pipefail
. "$(dirname "$0")/lib.sh"

case ${1:-} in -h | --help) usage ;; "") fail "which terms file? (see $0 --help)" ;; esac
[ $# = 1 ] || fail "one terms file (see $0 --help)"
need git grep locale
file=$(abspath "$1")
[ -r "$file" ] || fail "can't read the terms file"
# Read once: CI may hand it as a pipe (<(…)), which reads only once
raw_terms=$(cat -- "$file")
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || fail "this checkout isn't a git work tree"

# Case folds alike for git grep, grep and bash only in one locale, and beyond ASCII only in a UTF-8 one.
utf8=""
for candidate in C.UTF-8 C.utf8 en_US.UTF-8 en_US.utf8; do
  if [ "$(LC_ALL=$candidate locale charmap 2>/dev/null)" = UTF-8 ]; then
    utf8=$candidate
    break
  fi
done
[ -n "$utf8" ] || fail "this machine has no UTF-8 locale (C.UTF-8 or en_US.UTF-8) to match the terms in"
export LC_ALL=$utf8

terms=() lines=()
n=0
while IFS= read -r term || [ -n "$term" ]; do
  n=$((n + 1))
  term=${term#"${term%%[![:space:]]*}"} # without the blanks around it, as a line of blanks is none
  term=${term%"${term##*[![:space:]]}"}
  [ -n "$term" ] || continue
  terms+=("$term") lines+=("$n")
done <<<"$raw_terms"
[ "${#terms[@]}" -gt 0 ] || fail "the terms file has no term in it"

masked() { # masked <text>: every term in it as ***, in whatever case it's written there, inside a longer word too. Where
  # grep finds each (its own case folding, the one the search used: -b -o gives each match's byte offset), then the union
  # of those byte ranges as one *** each, so two terms that overlap leave nothing of either.
  local text=$1 term hit ranges
  ranges=$(for term in "${terms[@]}"; do grep -o -b -i -F -e "$term" <<<"$text" || true; done | while IFS= read -r hit; do
    [ -z "$hit" ] || printf '%s %s\n' "${hit%%:*}" "$(printf '%s' "${hit#*:}" | LC_ALL=C wc -c)"
  done | LC_ALL=C sort -n -k1,1)
  # The text on stdin, as grep read it: the environment holds only so much (128 KB a variable on Linux)
  RANGES=$ranges LC_ALL=C awk '{ t = t (NR > 1 ? "\n" : "") $0 } END {
    n = split(ENVIRON["RANGES"], r, "\n"); out = ""; pos = 0 # pos: the bytes of t done with
    for (i = 1; i <= n; i++) {
      if (split(r[i], f, " ") < 2) continue
      start = f[1] + 0; end = start + f[2]
      if (end <= pos) continue                                    # inside a range masked already
      if (start >= pos) out = out substr(t, pos + 1, start - pos) "***" # else it runs on from the one before
      pos = end
    }
    print out substr(t, pos + 1) }' <<<"$text"
}

step "Look for the terms in the tracked tree"
# -z: each path as it is, never C-quoted (a tab, a quote). staff-engineer: a path with a line break in it shows as two
# lines, each still masked.
paths=$(git ls-files -z | tr '\0' '\n') || fail "git can't list the tracked files (error above)"
found=""
for i in "${!terms[@]}"; do
  term=${terms[$i]} n=${lines[$i]}
  # -z -n -o: "<path>\0<line>\0<the match>" a line each, the match never shown. -a reads a binary file as text (-I would
  # skip it, and a term in one would ship all the same). git grep's exit 1 is "none"; anything above, an error.
  rc=0
  raw=$(git grep -z -a -n -o -i -w -F -e "$term" | tr '\0' '\001') || rc=$?
  [ "$rc" -le 1 ] || fail "git grep failed for the term on line $n (error above)"
  hits=$(while IFS= read -r hit; do
    [ -n "$hit" ] || continue
    at=${hit%$'\001'*}
    printf '%s:%s\n' "${at%$'\001'*}" "${at##*$'\001'}"
  done <<<"$raw" | uniq)
  rc=0
  named=$(grep -i -w -F -e "$term" <<<"$paths") || rc=$?
  [ "$rc" -le 1 ] || fail "grep failed on the paths for the term on line $n (error above)"
  found+=$(printf '%s\n' "$hits" | grep -v '^$' | sed "s/\$/  (term on line $n)/" || true)$'\n'
  found+=$(printf '%s\n' "$named" | grep -v '^$' | sed "s/\$/  (its path; term on line $n)/" || true)$'\n'
done

found=$(grep -v '^$' <<<"$found" || true)
if [ -n "$found" ]; then
  masked "$found"
  fail "$(grep -c . <<<"$found") places in the tracked tree hold one of the ${#terms[@]} terms (above, by file and line); nothing personal may ship"
fi
ok "none of the ${#terms[@]} terms is in the tracked tree"
