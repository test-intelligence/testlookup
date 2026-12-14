#!/usr/bin/env bash
# Is this commit still the tip of its branch on the remote?
#
#   leads_branch.sh <commit-sha> <remote-url> <ref>
#
# Prints "true" or "false" and exits 0. Exits 1 if the remote could not be read
# after several tries: the caller must not guess, because guessing "true" could
# publish or deploy an older commit over a newer one, and guessing "false"
# would silently stop every deployment.
#
# ci.yml runs one workflow per commit on main, so two commits can reach the
# publish and deploy jobs in either order. Whatever is immutable (an image
# tagged with its commit) is safe in any order. Whatever moves (the `latest`
# tag, the development cluster) is written only by the commit that still leads
# the branch.
set -euo pipefail

sha="${1:?commit sha}"
remote="${2:?remote url}"
ref="${3:?ref, for example refs/heads/main}"

[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "leads_branch.sh: not a full commit sha: $sha" >&2; exit 1; }

attempts="${LEADS_BRANCH_ATTEMPTS:-5}"
pause="${LEADS_BRANCH_PAUSE_SECONDS:-5}"
for attempt in $(seq 1 "$attempts"); do
  if line="$(git ls-remote --exit-code "$remote" "$ref" 2>/dev/null)"; then
    tip="${line%%[[:space:]]*}"
    if [[ "$tip" =~ ^[0-9a-f]{40}$ ]]; then
      if [[ "$tip" == "$sha" ]]; then echo "true"; else echo "false"; fi
      exit 0
    fi
  fi
  [[ "$attempt" -lt "$attempts" ]] && sleep "$pause"
done
echo "leads_branch.sh: could not read $ref from the remote after $attempts tries" >&2
exit 1
