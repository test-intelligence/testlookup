#!/usr/bin/env bash
# ============================================================
# TestLookup — rehearse an upgrade on a copy (TM-9 M6)
# ============================================================
# Restores the PostgreSQL part of a backup into a second database,
# "<name>_rehearsal", on the same server, and runs the target version's
# backend/scripts/rehearse_upgrade.py on it: upgrade, bring the older test
# management data in, compare, verify the audit trail, read, go back,
# upgrade again. The live database is not touched and the application keeps
# running. The copy is removed afterwards.
#
# The copy needs as much free space as the database, and the rehearsal reads
# every row several times: run it when the server is quiet.
#
# Usage:
#   make rehearse-upgrade                       # the newest backup, this checkout
#   make rehearse-upgrade TAG=v0.2.0            # release stack: the target images
#   make rehearse-upgrade FILE=backups/<name>.tar.gz
#   KEEP=1 make rehearse-upgrade                # leave the copy to look at
# ============================================================

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

FILE="${1:-${FILE:-}}"
TAG="${TAG:-}"
KEEP="${KEEP:-0}"

if [ -z "$FILE" ]; then
    FILE="$(ls -1t "$BACKUP_DIR"/testlookup-backup-*.tar.gz 2>/dev/null | head -1 || true)"
    [ -n "$FILE" ] || die "no backup found under $BACKUP_DIR. Run 'make backup' first, or name an archive: make rehearse-upgrade FILE=backups/<name>.tar.gz"
fi
case "$FILE" in
    /*|[A-Za-z]:*) : ;;
    *) FILE="$REPO_ROOT/$FILE" ;;
esac
[ -f "$FILE" ] || die "backup archive not found: $FILE"

# ── The target version's code, not the running one's ───────
if builds_from_source; then
    [ -z "$TAG" ] || die "TAG=$TAG has no effect on a stack built from source: check out $TAG, then run make rehearse-upgrade without TAG"
    log "Building the backend image from the current checkout (the running containers stay as they are)..."
    compose build backend
elif [ -n "$TAG" ]; then
    export TESTLOOKUP_VERSION="$TAG"
    if ! PROBLEM="$(check_images_carry_tag "$TAG")"; then
        case "$PROBLEM" in
            *"by digest"*) die "this install pins its images by digest, so TAG=$TAG selects none. For a rehearsal, leave the file with the digests out: TL_COMPOSE=\"docker compose -f docker-compose.release.yml\" make rehearse-upgrade TAG=$TAG" ;;
            *) die "$PROBLEM" ;;
        esac
    fi
    compose pull backend
fi

require_running postgres

STAGING="$(mktemp -d "${TMPDIR:-/tmp}/tl-rehearse-XXXXXX")"
COPY=""
cleanup() {
    if [ -n "$COPY" ] && [ "$KEEP" != "1" ]; then
        log "Removing the copy $COPY..."
        compose exec -T -e COPY="$COPY" -e PGOPTIONS=--client-min-messages=warning postgres sh -c \
            'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS \"$COPY\" WITH (FORCE);"' >/dev/null ||
            warn "could not remove the copy; remove the database $COPY by hand"
    fi
    rm -rf "$STAGING"
}
trap cleanup EXIT

ARCHIVE_COPY="$STAGING/archive.tar.gz"
log "Staging a private copy of $(basename "$FILE")..."
cp -- "$FILE" "$ARCHIVE_COPY"
log "Verifying archive structure, manifest, and component SHA-256 digests..."
compose run --rm --no-deps -T \
    -v "$(host_path "$ARCHIVE_COPY"):/restore/archive.tar.gz:ro" \
    backend python /app/scripts/ops_support.py verify-archive /restore/archive.tar.gz ||
    die "backup integrity verification failed; nothing was restored"
# backup.sh packs its staging folder, so the members are named "./<file>".
tar xzf "$ARCHIVE_COPY" -C "$STAGING" --no-same-owner --no-same-permissions ./postgres.dump ./manifest.json
log "Backup: created=$(manifest_get "$STAGING/manifest.json" created_at) app_version=$(manifest_get "$STAGING/manifest.json" app_version) alembic_head=$(manifest_get "$STAGING/manifest.json" alembic_head)"

# ── The copy ───────────────────────────────────────────────
LIVE="$(compose exec -T postgres sh -c 'printf %s "$POSTGRES_DB"' | tr -d '\r')"
[ -n "$LIVE" ] || die "could not read the database name from the postgres service"
case "$LIVE" in *rehearsal*) die "the live database is called $LIVE; the rehearsal would take it for a copy" ;; esac
COPY="${LIVE}_rehearsal"
log "Restoring the backup into $COPY..."
compose exec -T -e COPY="$COPY" -e PGOPTIONS=--client-min-messages=warning postgres sh -c '
    psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
        -c "DROP DATABASE IF EXISTS \"$COPY\" WITH (FORCE);" \
        -c "CREATE DATABASE \"$COPY\" OWNER \"$POSTGRES_USER\";" >/dev/null
'
compose exec -T -e COPY="$COPY" postgres sh -c \
    'pg_restore -U "$POSTGRES_USER" -d "$COPY" --no-owner --role "$POSTGRES_USER" --exit-on-error' \
    < "$STAGING/postgres.dump"

# ── The rehearsal ──────────────────────────────────────────
log "Rehearsing the upgrade on $COPY..."
STATUS=0
compose run --rm --no-deps -T backend python /app/scripts/rehearse_upgrade.py --database "$COPY" || STATUS=$?
echo ""
if [ "$STATUS" = "0" ]; then
    echo "REHEARSAL VERDICT: PASS — 'make upgrade${TAG:+ TAG=$TAG}' can follow."
else
    echo "REHEARSAL VERDICT: FAIL — do not upgrade yet. The live database was not changed."
fi
[ "$KEEP" != "1" ] || echo "KEEP=1: the copy $COPY is still there."
exit "$STATUS"
