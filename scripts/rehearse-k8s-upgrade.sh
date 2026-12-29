#!/usr/bin/env bash
# Rehearse an upgrade on a copy of the database, as one Kubernetes Job (TM-9 M6).
# Usage: scripts/rehearse-k8s-upgrade.sh <namespace> <new-backend-image> [backup-archive]
#
# With an archive of the backup component (its bare name in the backups
# volume), the Job checks it, restores its PostgreSQL part into the database
# REHEARSAL_DB on the same server, runs the new image's rehearse_upgrade.py on
# it and removes it. Without one, REHEARSAL_DB must already hold a copy that you
# made (managed databases); it stays. The live database and the running release
# are not touched. Runbook: docs/operations/upgrade-test-management.md.
#
# It runs in a pod of its own, never in an API pod: it needs up to 1.5 GiB, and
# an API container that runs out of memory restarts.
#
# REHEARSAL_DB               the copy (default testlookup_rehearsal). The name must contain "rehearsal".
# REHEARSAL_KEEP=1           leave a copy that this Job restored
# REHEARSAL_TIMEOUT_SECONDS  default 7200
# REHEARSAL_POSTGRES_IMAGE   PostgreSQL client image (default: the one the restore CronJob uses)
# REHEARSAL_RUN_AS_USER      UID of the containers (default 1000); "none" leaves it to the cluster (OpenShift)

set -euo pipefail

NAMESPACE="${1:-}"
BACKEND_IMAGE="${2:-}"
ARCHIVE="${3:-}"
KCLI="${KCLI:-kubectl}"
COPY="${REHEARSAL_DB:-testlookup_rehearsal}"
KEEP="${REHEARSAL_KEEP:-0}"
TIMEOUT_SECONDS="${REHEARSAL_TIMEOUT_SECONDS:-7200}"
POLL_SECONDS="${REHEARSAL_POLL_SECONDS:-5}"
RUN_AS_USER="${REHEARSAL_RUN_AS_USER:-1000}"

refuse() { echo "ERROR: $*" >&2; exit 2; }
[[ -n "$NAMESPACE" && -n "$BACKEND_IMAGE" ]] || {
  echo "Usage: $0 <namespace> <new-backend-image> [backup-archive]" >&2; exit 2;
}
[[ "$NAMESPACE" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || refuse "invalid Kubernetes namespace: $NAMESPACE"
[[ "$BACKEND_IMAGE" =~ ^[A-Za-z0-9._/:@+-]+$ ]] || refuse "invalid backend image reference: $BACKEND_IMAGE"
[[ -z "$ARCHIVE" || "$ARCHIVE" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]] || refuse "the archive must be a bare file name in the backups volume, got: $ARCHIVE"
[[ "$COPY" =~ ^[a-z0-9_]+$ && "$COPY" == *rehearsal* ]] || refuse "REHEARSAL_DB must be lower-case letters, digits and _ and contain \"rehearsal\", got: $COPY"
[[ "$TIMEOUT_SECONDS" =~ ^[1-9][0-9]*$ ]] || refuse "REHEARSAL_TIMEOUT_SECONDS must be a positive integer"
[[ "$POLL_SECONDS" =~ ^[0-9]+$ ]] || refuse "REHEARSAL_POLL_SECONDS must be a non-negative integer"
if [[ "$RUN_AS_USER" == "none" ]]; then
  RUN_AS_USER="null"   # the same as leaving the field out
elif [[ ! "$RUN_AS_USER" =~ ^[1-9][0-9]*$ ]]; then
  refuse "REHEARSAL_RUN_AS_USER must be a non-zero UID or \"none\""
fi
command -v "$KCLI" >/dev/null || { echo "ERROR: $KCLI not found in PATH" >&2; exit 1; }

JOB_NAME="testlookup-rehearsal-$(date -u +%Y%m%d%H%M%S)-$RANDOM"

# The scripts volume is the running release's; only what 0.1.1 already had is used from it.
INIT_CONTAINERS=""
VOLUMES=""
ARGS="\"--database\", \"$COPY\""
LABELS="app: testlookup-rehearsal
        app.kubernetes.io/component: worker"
if [[ -n "$ARCHIVE" ]]; then
  LABELS="app: testlookup-backup
        app.kubernetes.io/component: rehearsal"
  # A private registry's copy of the image, when the overlay names one.
  POSTGRES_IMAGE="${REHEARSAL_POSTGRES_IMAGE:-$("$KCLI" -n "$NAMESPACE" get cronjob testlookup-restore \
    -o jsonpath='{.spec.jobTemplate.spec.template.spec.initContainers[?(@.name=="postgres")].image}' 2>/dev/null || true)}"
  POSTGRES_IMAGE="${POSTGRES_IMAGE:-postgres:16-alpine}"
  [[ "$POSTGRES_IMAGE" =~ ^[A-Za-z0-9._/:@+-]+$ ]] || refuse "invalid PostgreSQL image reference: $POSTGRES_IMAGE"
  [[ "$KEEP" == "1" ]] || ARGS="$ARGS, \"--drop\""
  HARDENED="securityContext:
            allowPrivilegeEscalation: false
            capabilities:
              drop: [\"ALL\"]"
  MOUNTS="volumeMounts:
            - {name: scripts, mountPath: /scripts}
            - {name: staging, mountPath: /staging}
            - {name: backups, mountPath: /backups, readOnly: true}"
  INIT_CONTAINERS="initContainers:
        - name: verify
          image: $POSTGRES_IMAGE
          command: [\"/bin/sh\", \"/scripts/restore.sh\", \"verify\"]
          env:
            - {name: RESTORE_FILE, value: \"$ARCHIVE\"}
            - {name: RESTORE_CONFIRM, value: \"yes\"}
          $MOUNTS
          $HARDENED
        - name: copy
          image: $POSTGRES_IMAGE
          command: [\"/bin/sh\", \"-euc\"]
          args:
            - |
              SCRIPT=rehearsal
              . /scripts/lib.sh
              pg_setup
              wait_for postgres postgres_ready
              export PGOPTIONS=--client-min-messages=warning
              psql -q -v ON_ERROR_STOP=1 -d \"\$PG_DBNAME\" \\
                -c \"DROP DATABASE IF EXISTS $COPY WITH (FORCE)\" -c \"CREATE DATABASE $COPY\"
              case \"\$PG_DBNAME\" in
                postgresql://*) TARGET=\$(printf '%s' \"\$PG_DBNAME\" | sed 's#^\\(postgresql://[^/]*/\\)[^?]*#\\1$COPY#') ;;
                *) TARGET=$COPY ;;
              esac
              pg_restore --no-owner --exit-on-error --dbname=\"\$TARGET\" /staging/postgres.dump
              log \"restored into $COPY\"
          env:
            - name: DATABASE_URL
              valueFrom: {secretKeyRef: {name: testlookup-secrets, key: DATABASE_URL, optional: true}}
            - name: POSTGRES_PASSWORD
              valueFrom: {secretKeyRef: {name: testlookup-secrets, key: POSTGRES_PASSWORD, optional: true}}
          envFrom:
            - configMapRef: {name: testlookup-config}
          $MOUNTS
          $HARDENED"
  VOLUMES="volumes:
        - name: scripts
          configMap: {name: testlookup-backup-scripts}
        - name: staging
          emptyDir: {sizeLimit: 20Gi}
        - name: backups
          persistentVolumeClaim: {claimName: testlookup-backups}"
fi

echo "==> Creating Job $JOB_NAME: ${ARCHIVE:-the copy that is there} -> $COPY, $BACKEND_IMAGE"
# The labels decide what the network policies let the pod reach: PostgreSQL, as
# the backup pods or as a worker. Never the API's label: its Service would send
# live requests to this pod.
cat <<YAML | "$KCLI" create -f -
apiVersion: batch/v1
kind: Job
metadata:
  name: ${JOB_NAME}
  namespace: ${NAMESPACE}
  labels:
    app.kubernetes.io/name: testlookup
    app.kubernetes.io/component: rehearsal
spec:
  backoffLimit: 0
  activeDeadlineSeconds: ${TIMEOUT_SECONDS}
  ttlSecondsAfterFinished: 604800
  template:
    metadata:
      labels:
        app.kubernetes.io/name: testlookup
        ${LABELS}
    spec:
      automountServiceAccountToken: false
      restartPolicy: Never
      securityContext:
        runAsNonRoot: true
        runAsUser: ${RUN_AS_USER}
        runAsGroup: ${RUN_AS_USER}
        fsGroup: ${RUN_AS_USER}
        seccompProfile:
          type: RuntimeDefault
      ${INIT_CONTAINERS}
      containers:
        - name: rehearse
          image: ${BACKEND_IMAGE}
          imagePullPolicy: IfNotPresent
          command: ["python", "/app/scripts/rehearse_upgrade.py"]
          args: [${ARGS}]
          envFrom:
            - secretRef:
                name: testlookup-secrets
          env:
            - {name: PG_PROCESS_ROLE, value: operation}
            - {name: PG_PROCESSES_PER_POD, value: "1"}
            - {name: PG_POOL_SIZE, value: "1"}
            - {name: PG_MAX_OVERFLOW, value: "1"}
          resources:
            requests: {cpu: 100m, memory: 512Mi}
            limits: {cpu: "1", memory: 1536Mi}
          securityContext:
            allowPrivilegeEscalation: false
            capabilities:
              drop: ["ALL"]
      ${VOLUMES}
YAML

left_over() {
  [[ -z "$ARCHIVE" ]] || echo "If the database $COPY is still there, the next rehearsal replaces it; or drop it by hand." >&2
}
DEADLINE=$((SECONDS + TIMEOUT_SECONDS))
while (( SECONDS < DEADLINE )); do
  CONDITIONS="$("$KCLI" -n "$NAMESPACE" get job "$JOB_NAME" \
    -o jsonpath='{range .status.conditions[*]}{.type}={.status}{"\n"}{end}' 2>/dev/null || true)"
  if grep -qx 'Complete=True' <<<"$CONDITIONS"; then
    "$KCLI" -n "$NAMESPACE" logs "job/$JOB_NAME" --all-containers=true
    echo "==> Rehearsal passed. The upgrade can follow."
    exit 0
  fi
  if grep -qx 'Failed=True' <<<"$CONDITIONS"; then
    "$KCLI" -n "$NAMESPACE" logs "job/$JOB_NAME" --all-containers=true >&2 || true
    "$KCLI" -n "$NAMESPACE" describe job "$JOB_NAME" >&2 || true
    echo "ERROR: the rehearsal failed: do not upgrade yet. The live database was not changed." >&2
    left_over
    exit 1
  fi
  sleep "$POLL_SECONDS"
done
echo "ERROR: the rehearsal did not finish within ${TIMEOUT_SECONDS}s (REHEARSAL_TIMEOUT_SECONDS): $NAMESPACE/$JOB_NAME" >&2
left_over
exit 1
