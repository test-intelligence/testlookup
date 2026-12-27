#!/usr/bin/env bash
# Prepare a dependency-only image from the trusted backend lock. No PR files enter this build.
set -euo pipefail
root="$(cd "$(dirname "$0")"/.. && pwd)"
context="$(mktemp -d)"
trap 'rm -rf -- "$context"' EXIT
cd "$root/backend"
awk '/^(pytest|pluggy|iniconfig|packaging|pygments)==/ {emit=1} emit {print; if ($0 !~ /\\$/) emit=0}' requirements-lock.txt > "$context/pytest.lock"
test "$(grep -c '==' "$context/pytest.lock")" = 5
uv pip install --python 3.14 --no-deps --require-hashes --no-build --target "$context/deps" -r "$context/pytest.lock"
cat > "$context/Dockerfile" <<'EOF'
FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
COPY --chown=1000:1000 deps /usr/local/lib/python3.14/site-packages/
USER 1000:1000
RUN python -I -B -c 'import pytest; print(pytest.__version__)'
EOF
docker build --network=none --pull=false -t testlookup-pytest-offline:review "$context"
docker image inspect testlookup-pytest-offline:review --format '{{.Id}}'
