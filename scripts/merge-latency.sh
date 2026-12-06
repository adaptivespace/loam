#!/usr/bin/env bash
# How long a reviewed pull request waits to merge: for the pull requests merged into main in a window of days,
# the median, the 90th percentile and the count of the time from the head commit to the merge, and of the time from
# opening to the merge for context. Reads GitHub through gh, with the access gh already has; changes nothing.
# The head commit's committer date stands in for the approval, which GitHub doesn't record (the reviews are agents'):
# the approval comes after the last fix, so what's left is the wait for CI and the merge. It's when the commit was
# made, not pushed (GitHub keeps no time for a push that isn't forced): a commit pushed later counts that delay too.
# Days are UTC, both ends included; a pull request merged into a branch of a stack isn't in it.
#
# Usage: scripts/merge-latency.sh [--since DAY] [--until DAY] [--list]
#   --since DAY   the first day, e.g. 2026-11-03 (default: six days ago, so the last seven days)
#   --until DAY   the last day, e.g. 2026-11-10 (default: up to now)
#   --list        each pull request too, in the order merged
set -euo pipefail
. "$(dirname "$0")/lib.sh"

since="" until="" list=0
while [ $# -gt 0 ]; do
  case $1 in
    --since | --until)
      [[ ${2:-} =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || fail "$1 needs a day as YYYY-MM-DD, e.g. 2026-11-03"
      if [ "$1" = --since ]; then since=$2; else until=$2; fi
      shift
      ;;
    --list) list=1 ;;
    -h | --help) usage ;;
    *) fail "unknown argument: $1 (see $0 --help)" ;;
  esac
  shift
done
need gh
[ -n "$since" ] || since=$(date -u -v-6d +%F 2>/dev/null || date -u -d "6 days ago" +%F)
[ -z "$until" ] || [[ ! $until < $since ]] || fail "--until $until is before --since $since"
window="$since to ${until:-now}"

# One line per pull request merged in the window: number, head commit, opened, merged (seconds since 1970). The days
# are checked above, so they go into the filter as they are.
rows=$(gh api --paginate "repos/{owner}/{repo}/pulls?state=closed&base=main&sort=created&direction=desc&per_page=100" \
  --jq ".[] | select(.merged_at != null and .merged_at[0:10] >= \"$since\" and (\"$until\" == \"\" or .merged_at[0:10] <= \"$until\"))
    | \"\(.number) \(.head.sha) \(.created_at | fromdateiso8601) \(.merged_at | fromdateiso8601)\"") ||
  fail "can't list the pull requests (the error above)"
if [ -z "$rows" ]; then
  echo "No pull request merged into main, $window (UTC)."
  exit 0
fi

table="" # a line per pull request, in the order merged: number, head commit to merge, opened to merge (seconds)
while read -r number sha created merged; do
  committed=$(gh api "repos/{owner}/{repo}/commits/$sha" --jq '.commit.committer.date | fromdateiso8601') ||
    fail "can't read #$number's head commit ${sha:0:7} (the error above)"
  table+="$number $((merged - committed)) $((merged - created))"$'\n'
done < <(sort -k 4,4n <<<"$rows")
table=${table%$'\n'}

hm() { # hm <seconds>: as 1h 05m, rounded to the minute
  awk -v s="$1" 'BEGIN { m = int((s < 0 ? -s : s) / 60 + 0.5); printf "%s%dh %02dm", (s < 0 ? "-" : ""), int(m / 60), m % 60 }'
}
stats() { # stats <column>: that column's median (the middle two's mean for an even count) and p90 (nearest rank)
  cut -d ' ' -f "$1" <<<"$table" | sort -n | awk '{ v[NR] = $1 } END {
    p = int(0.9 * NR); if (p < 0.9 * NR) p++
    printf "%.0f %.0f\n", (NR % 2 ? v[(NR + 1) / 2] : (v[NR / 2] + v[NR / 2 + 1]) / 2), v[p] }'
}

if [ "$list" = 1 ]; then
  echo "PR     head commit → merged  opened → merged"
  while read -r number latency open; do
    printf '#%-5s %-21s %s\n' "$number" "$(hm "$latency")" "$(hm "$open")"
  done <<<"$table"
  echo
fi
echo "Pull requests merged into main, $window (UTC): $(wc -l <<<"$table" | tr -d ' ')"
read -r median p90 <<<"$(stats 2)"
echo "  Head commit → merged: median $(hm "$median"), p90 $(hm "$p90")"
read -r median p90 <<<"$(stats 3)"
echo "  Opened → merged:      median $(hm "$median"), p90 $(hm "$p90")"
