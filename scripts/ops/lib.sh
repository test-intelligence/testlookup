# shellcheck shell=bash
# ============================================================
# TestLookup ops — shared helpers for backup/restore/upgrade
# ============================================================
# Sourced by backup.sh / restore.sh / preflight.sh / upgrade.sh /
# rehearse-upgrade.sh.
# Everything here talks to the stack through `docker compose`
# (exec/run) so the host needs nothing beyond docker + bash.
#
# Override points (all optional):
#   TL_COMPOSE   full compose invocation, e.g.
#                TL_COMPOSE="docker compose -f docker-compose.release.yml -p testlookup"
#                Name every override the install runs with (images, airgap,
#                monitoring ...): these scripts recreate services from it.
#   BACKUP_DIR   where archives land (default: <repo>/backups)
#   TL_API       backend base URL for health checks (default http://localhost:8000)
# ============================================================

set -euo pipefail

# Git Bash (MSYS) rewrites container-side paths like /data into Windows paths
# when calling native executables. Disable that: container paths must be passed
# through verbatim; host paths are converted explicitly via host_path().
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL='*'

OPS_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$OPS_LIB_DIR/../.." && pwd)"
BACKUP_DIR="${BACKUP_DIR:-$REPO_ROOT/backups}"
TL_API="${TL_API:-http://localhost:8000}"

DATASTORE_SERVICES=(postgres mongo redis minio)
# Services that never touch the datastores backup/restore works on. Everything
# else counts as application (app_services below), so a new worker is stopped
# without having to be listed here.
SUPPORT_SERVICES=(ollama chromadb prometheus grafana jaeger loki otel-collector alertmanager)

compose() {
    # shellcheck disable=SC2086  # TL_COMPOSE is intentionally word-split
    ${TL_COMPOSE:-docker compose} "$@"
}

log()  { printf '==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# Convert a POSIX-ish host path into something `docker run -v` accepts on every
# platform. On Git Bash, /c/Users/... must become C:/Users/... explicitly
# because MSYS path conversion is disabled above.
host_path() {
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -m "$1"
    else
        printf '%s\n' "$1"
    fi
}

# Space-separated list of services defined by the active compose file(s).
defined_services() {
    compose config --services 2>/dev/null || true
}

service_running() {
    # Not `grep -q`: it stops at the match, compose fails on the closed pipe, and under pipefail
    # a service that runs counts as stopped.
    compose ps --status running --services 2>/dev/null | grep -x "$1" >/dev/null
}

require_running() {
    local s
    for s in "$@"; do
        service_running "$s" || die "service '$s' is not running — start the stack first (make dev / docker compose up -d)"
    done
}

# Named volume mounted at <dest> inside <service>'s container.
volume_for() {
    local service="$1" dest="$2" cid
    cid="$(compose ps -q "$service")"
    [ -n "$cid" ] || die "no container found for service '$service'"
    docker inspect -f '{{range .Mounts}}{{if eq .Destination "'"$dest"'"}}{{.Name}}{{end}}{{end}}' "$cid"
}

# Alembic head currently recorded in the database (empty when unavailable —
# e.g. postgres down or a fresh cluster with no alembic_version table yet).
pg_alembic_head() {
    compose exec -T postgres sh -c \
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version" 2>/dev/null' \
        2>/dev/null | tr -d '[:space:]' || true
}

# Read a flat string value out of a manifest.json WE wrote (backup.sh emits
# one key per line) — deliberately not a general JSON parser, so restore has
# no host-side python/jq dependency.
manifest_get() {
    local file="$1" key="$2"
    sed -n 's/.*"'"$key"'"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$file" | head -1
}

# Poll <url> until HTTP 200 or <timeout> seconds elapse.
wait_for_ready() {
    local url="$1" timeout="${2:-300}" waited=0
    until curl -sf "$url" >/dev/null 2>&1; do
        sleep 5
        waited=$((waited + 5))
        if [ "$waited" -ge "$timeout" ]; then
            return 1
        fi
        printf '.'
    done
    printf '\n'
    return 0
}

run_smoke() {
    ( cd "$REPO_ROOT" && { python3 scripts/smoke.py 2>/dev/null || python scripts/smoke.py; } )
}

# Every service of the active compose file(s) that is not a datastore or a
# support service, one per line. Profiled services count: they may be running.
app_services() {
    local s
    { compose --profile "*" config --services 2>/dev/null || defined_services; } | tr -d '\r' | sort -u |
        while IFS= read -r s; do
            case " ${DATASTORE_SERVICES[*]} ${SUPPORT_SERVICES[*]} " in
                *" $s "*) ;;
                *) [ -z "$s" ] || printf '%s\n' "$s" ;;
            esac
        done
}

# Stop the application layer, keep datastores up.
stop_app_services() {
    local to_stop=() s
    while IFS= read -r s; do
        to_stop+=("$s")
    done < <(app_services)
    # Going on with the app still writing would corrupt the backup or restore.
    [ "${#to_stop[@]}" -gt 0 ] || die "could not list the application services (check TL_COMPOSE and .env); nothing was stopped"
    compose --profile "*" stop "${to_stop[@]}"
}

# The stack builds its images from source rather than pulling them.
builds_from_source() {
    # Not grep -q: it stops at the first match, compose then fails on the closed
    # pipe when its output is longer than a pipe holds, and pipefail says "no".
    compose config 2>/dev/null | grep -E '^[[:space:]]+build:' >/dev/null
}

# Succeeds when every TestLookup image the compose file(s) select carries tag
# <tag>; otherwise prints why not. Call it with TESTLOOKUP_VERSION exported.
check_images_carry_tag() {
    local tag="$1" images ref
    images="$(compose config --images 2>/dev/null | tr -d '\r' | grep -E '/(backend|frontend|mcp)([:@]|$)' | sort -u)" || true
    if [ -z "$images" ]; then
        echo "could not read the application images from the compose configuration (check TL_COMPOSE and .env)"
        return 1
    fi
    while IFS= read -r ref; do
        case "$ref" in
            *@sha256:*)
                echo "this install pins its images by digest ($ref), so TAG=$tag cannot change them. Rerun the installer with TL_INSTALLER_VERSION=$tag instead: it writes the new digests (docs/operations/deploy-compose.md, \"Upgrading a release install\")"
                return 1 ;;
            *":$tag") ;;
            *)
                echo "the compose configuration selects $ref, not tag $tag"
                return 1 ;;
        esac
    done <<< "$images"
}

# The image that tars and untars the object-store volume. The digest is the one
# deploy/images.manifest.txt lists for the telemetry stack, so it is fetched
# and checked by content, not by a tag that can move. On a host with no
# registry access (the air-gapped install loads images from a bundle, and a
# loaded image has no registry digest), name the loaded image instead:
#   TL_VOLUME_HELPER_IMAGE=busybox:1.36
VOLUME_HELPER_IMAGE="${TL_VOLUME_HELPER_IMAGE:-busybox:1.36@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662}"
case "$VOLUME_HELPER_IMAGE" in
    *@sha256:*) ;;
    *) echo "note: TL_VOLUME_HELPER_IMAGE=$VOLUME_HELPER_IMAGE is not pinned by digest; it is used as named" >&2 ;;
esac
