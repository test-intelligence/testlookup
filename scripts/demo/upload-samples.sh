#!/usr/bin/env bash
# Upload sample result files to a local demo stack (make demo / make quickstart).
#
# Waits for the API, then for the first project of the background seed: before
# it exists an upload has no project to go to. Exits non-zero when a wait runs
# out or any upload fails, so the demo is not announced without its data.
#
# Usage: scripts/demo/upload-samples.sh FILE...
#   TL_API                 API base URL (default http://localhost:8000)
#   TL_DEMO_WAIT_SECONDS   limit for each wait (default 300)
set -euo pipefail

API="${TL_API:-http://localhost:8000}"
WAIT="${TL_DEMO_WAIT_SECONDS:-300}"

die() { echo "ERROR: $*" >&2; exit 1; }

if python3 -c "" >/dev/null 2>&1; then PY=python3
elif python -c "" >/dev/null 2>&1; then PY=python
else die "python3 or python is required to read the API's answers"; fi

# json <expression over d>: evaluate it on the JSON document on stdin.
json() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print($1)" 2>/dev/null | tr -d '\r'; }

api() { curl -sf --max-time 30 "$@"; }

ready() { api "$API/health/ready" >/dev/null 2>&1; }
first_project() {
  PROJECT="$(api "$API/api/v1/projects" -H "Authorization: Bearer $TOKEN" | json 'd[0]["id"] if d else ""')" || return 1
  [ -n "$PROJECT" ]
}

wait_for() {  # wait_for <command>: succeeds as soon as it does, fails after WAIT seconds
  local end=$((SECONDS + WAIT))
  until "$1"; do
    [ "$SECONDS" -lt "$end" ] || return 1
    sleep 2
  done
}

echo "==> Waiting for the backend (up to ${WAIT}s)..."
wait_for ready || die "the backend was not ready after ${WAIT}s. See: docker compose logs backend db-migrate"

TOKEN="$(api -X POST "$API/api/v1/auth/dev-login?role=admin" | json 'd["access_token"]')" ||
  die "Quick Login failed. .env needs APP_ENV=development and DEV_AUTO_LOGIN_ENABLED=true."

echo "==> Backend ready. Waiting for the seed to create the demo projects (up to ${WAIT}s)..."
wait_for first_project || die "no project appeared after ${WAIT}s. See: docker compose logs seed-init"

echo "==> Uploading sample test results..."
failed=0
for file in "$@"; do
  echo "  Uploading $file"
  if ! api -o /dev/null -S -X POST "$API/api/v1/ingest/file" \
      -H "Authorization: Bearer $TOKEN" \
      -F "file=@$file" -F "project_id=$PROJECT" \
      -F "build_number=demo-$(date +%s)" -F "format=auto"; then
    failed=$((failed + 1))
  fi
done
[ "$failed" -eq 0 ] || die "$failed of $# sample uploads failed. The stack is running; see: docker compose logs backend"
echo "==> Uploaded $# sample files."
