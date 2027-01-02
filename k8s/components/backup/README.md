# Kubernetes backup and restore (re-audit M25)

Namespace `testlookup` throughout. Enabled in the `reference K3s install` and
`openshift-artifactory` overlays, whose Postgres, MongoDB and MinIO run in the
cluster. To enable it elsewhere, add to the overlay's `kustomization.yaml`:

```yaml
components:
  - ../../components/backup
```

## What is backed up

A daily CronJob (`testlookup-backup`, 02:17, cluster time zone, usually UTC)
writes one archive to the `testlookup-backups` PVC:

```
testlookup-backup-<UTC timestamp>.tar.gz
  manifest.json       versions, alembic head, sha256 of every component
  postgres.dump       pg_dump -Fc (all relational data)
  mongo.archive.gz    mongodump --archive --gzip (pipeline + audit event logs)
  minio_data.tar.gz   every bucket and object (reports, compliance packs, RAG docs)
```

Redis, ChromaDB and Ollama are left out on purpose, as in
`scripts/ops/backup.sh`: they are rebuildable, and replaying a stale Celery
queue after a restore is dangerous.

`pg_dump` comes from `postgres:16-alpine`. An external PostgreSQL newer than 16
needs a matching client image. If `DATABASE_URL` carries asyncpg-only query
parameters (such as `?ssl=require`), set `POSTGRES_HOST`, `POSTGRES_PORT`,
`POSTGRES_USER`, `POSTGRES_DB` and `POSTGRES_PASSWORD` instead. `lib.sh` falls
back to them.

## Retention

The newest `BACKUP_KEEP` archives are kept; the default is 14, which is two
weeks of dailies. Set it on the `finalize` container. Older archives are
deleted at the end of each successful run. A failed run writes nothing and
deletes nothing.

## Checking it works

```sh
kubectl -n testlookup get cronjob testlookup-backup
kubectl -n testlookup create job testlookup-backup-now --from=cronjob/testlookup-backup
kubectl -n testlookup wait --for=condition=complete job/testlookup-backup-now --timeout=30m
kubectl -n testlookup logs job/testlookup-backup-now --all-containers
```

(Name a manual Job `testlookup-backup-<something>` so the failure alert
covers it too.)

An archive also serves to try an upgrade on a copy of the database:
[Upgrade test management from 0.1.1](../../../docs/operations/upgrade-test-management.md).

## Alerts

`k8s/monitoring` (opt-in, Prometheus Operator) ships two rules for this
component, from `infra/monitoring/prometheus-rules/testlookup-alerts.yml`:

| Alert | Fires when |
|---|---|
| `TestLookupBackupJobFailed` | a Job owned by the `testlookup-backup` CronJob (or named `testlookup-backup-*`) has FAILED: its `Failed` condition is true (`kube_job_failed`), which is set only once every retry (`backoffLimit`) failed. A backup whose first pod failed and whose retry succeeded does not fire. It keeps firing while the failed Job exists: fix the cause, then `kubectl -n testlookup delete job <name>`. A finished Job is removed after three days. |
| `TestLookupBackupStale` | no successful run for 26 hours (`kube_cronjob_status_last_successful_time`), including a CronJob that is suspended or has never succeeded. |

Both read **kube-state-metrics**. kube-prometheus-stack deploys and scrapes
it; on any other Prometheus, scrape kube-state-metrics or these rules have no
data and stay silent.

## Network access

The backup pod may reach DNS and the in-namespace Postgres (5432), MongoDB
(27017) and MinIO (9000), nothing else (`networkpolicy.yaml`). If your stores
are external, add an egress rule for their addresses in your overlay; until
you do, the backup fails and `TestLookupBackupJobFailed` fires.

## Credentials

Each container reads only its own store's keys from the `testlookup-secrets`
Secret, one `secretKeyRef` per key: the PostgreSQL containers `DATABASE_URL`
and `POSTGRES_PASSWORD`, the MongoDB containers `MONGO_URI`, the object-store
containers `MINIO_ACCESS_KEY` and `MINIO_SECRET_KEY`. `finalize` and `verify`
read none. The application's signing and encryption keys never reach a backup
or restore pod. If your MongoDB requires a user and password, they must be in
`MONGO_URI` (the K3s and OpenShift deploy scripts write it that way).

## Troubleshooting: "Connection refused" in the first second

Each phase waits for its own store before touching it: `pg_isready` for
Postgres, a `mongosh` ping for MongoDB, and MinIO's `/minio/health/live`. It
polls every `BACKUP_WAIT_INTERVAL` seconds (default 2) and fails loudly after
`BACKUP_WAIT_SECONDS` (default 120).

The wait exists because of the first live run on the reference K3s install. k3s enforces
NetworkPolicy with kube-router, which programs a new pod's label-matched allow
rules shortly after the pod starts. Until then the namespace's
`default-deny-all` rejects the pod's traffic. `pg_dump` therefore failed in its
first second with `Connection refused` on both attempts, although the
policies, labels and Service were correct and DNS resolved (namespace-wide
rules apply at once). Calico and other enforcers have similar startup windows.

If a phase still logs `not reachable after …s`, the store really is
unreachable: check the store's pod, the `allow-backup-*` NetworkPolicies and
the Service.

## Off-cluster copy

The backup volume often shares storage with the data it protects. Copy the
archives to a secure machine outside the cluster. Run between backup and
restore jobs so the ReadWriteOnce volume is free and retention cannot remove
a file mid-copy.

`kubectl cp` runs `tar` in a running container. The example starts a temporary
reader using the backup job's own image, mounts the claim read-only, waits for
readiness and removes the reader even if the copy fails. It needs permission
to create and delete pods and use `pods/exec`. No network policy change is
needed. The UID and group match the backup writer. If your cluster assigns
them, omit `runAsUser` and `runAsGroup` as on your writer.

```sh
(
  set -eu
  umask 077
  dest=$(mktemp -d ./testlookup-backups.XXXXXX)
  image=$(kubectl -n testlookup get cronjob testlookup-backup \
    -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].image}')
  pod=$(kubectl -n testlookup create -f - -o jsonpath='{.metadata.name}' <<EOF
apiVersion: v1
kind: Pod
metadata:
  generateName: testlookup-copy-
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 3600
  terminationGracePeriodSeconds: 1
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 1000
    runAsGroup: 1000
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: reader
      image: "$image"
      command: ["sleep", "3600"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities: {drop: ["ALL"]}
      volumeMounts:
        - {name: archives, mountPath: /backups, readOnly: true}
  volumes:
    - name: archives
      persistentVolumeClaim: {claimName: testlookup-backups, readOnly: true}
EOF
  )
  trap 'kubectl -n testlookup delete pod "$pod" --ignore-not-found' 0
  kubectl -n testlookup wait --for=condition=Ready "pod/$pod" --timeout=2m
  kubectl -n testlookup cp "$pod:/backups" "$dest"
  ls -lh "$dest"/testlookup-backup-*.tar.gz
)
```

Allow more than one hour in both the deadline and sleep command for larger
copies. Protect the destination as carefully as the database and verify the
archives before relying on them.

## Restore (runbook)

A restore replaces the current Postgres and MongoDB contents and re-uploads
every MinIO object from the archive.

1. **Pick the archive.**

   ```sh
   kubectl -n testlookup run ls-backups --rm -it --restart=Never --image=busybox:1.36 \
     --overrides='{"spec":{"volumes":[{"name":"b","persistentVolumeClaim":{"claimName":"testlookup-backups"}}],"containers":[{"name":"ls","image":"busybox:1.36","command":["ls","-l","/backups"],"volumeMounts":[{"name":"b","mountPath":"/backups"}]}]}}'
   ```

2. **Stop writers.** Suspend the backup and scale the app to zero:

   ```sh
   kubectl -n testlookup patch cronjob testlookup-backup -p '{"spec":{"suspend":true}}'
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=api --replicas=0
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=worker --replicas=0
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=scheduler --replicas=0
   kubectl -n testlookup scale deployment testlookup-mcp --replicas=0
   ```

3. **Request the restore.** Nothing runs until `RESTORE_CONFIRM` is `yes`:

   ```sh
   kubectl -n testlookup patch configmap testlookup-restore-request --type merge \
     -p '{"data":{"RESTORE_FILE":"testlookup-backup-20260911T021700Z.tar.gz","RESTORE_CONFIRM":"yes"}}'
   ```

4. **Run it.**

   ```sh
   kubectl -n testlookup create job restore-now --from=cronjob/testlookup-restore
   kubectl -n testlookup wait --for=condition=complete job/restore-now --timeout=4h
   kubectl -n testlookup logs job/restore-now --all-containers
   ```

   `verify` reads the archive's listing before it unpacks anything. The
   archive must hold exactly `manifest.json` and the three component files,
   each once and each a regular file, and the manifest must name each of
   those files with its sha256. Anything else (an extra member, a link, a
   missing file, a digest that does not match, a manifest schema other than
   2) stops the Job there, with nothing left in the staging volume and no
   datastore touched. Set `RESTORE_MAX_ARCHIVE_BYTES` in
   `testlookup-restore-request` to also refuse an archive larger than you
   expect. Postgres is restored in a single transaction.

   These checks show that the archive is intact and is what the backup job
   wrote. They do not show who wrote it: a digest inside an archive cannot
   vouch for that archive. Restore only from the backups volume this
   component writes, or from a copy whose checksum you recorded yourself
   when you took it off the cluster.

   If the Job fails after `postgres` succeeded (in `mongo` or `minio`), the
   stores no longer match each other. Keep the application scaled down, fix
   the cause, and run the whole restore again from the same archive: each
   phase replaces its store, so a second run converges.

5. **Migrate, then start.** The backup may predate the running code. Run the
   migrations with the deployed backend image, then scale the app back up.
   Flush Redis, so queued tasks do not refer to data that no longer exists:

   ```sh
   bash scripts/run-k8s-migrations.sh testlookup <backend image of the running release>
   kubectl -n testlookup exec deploy/testlookup-redis -- redis-cli FLUSHALL   # in-cluster Redis
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=api --replicas=2
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=worker --replicas=1
   kubectl -n testlookup scale deployment -l app.kubernetes.io/component=scheduler --replicas=1
   kubectl -n testlookup scale deployment testlookup-mcp --replicas=1
   ```

   Then re-apply the overlay (`kubectl apply -k k8s/overlays/<name>`). This
   restores the replica counts and resets `RESTORE_CONFIRM` to `no`. Resume
   the backup:

   ```sh
   kubectl -n testlookup patch cronjob testlookup-backup -p '{"spec":{"suspend":false}}'
   ```

6. **Check.** Open the dashboard and confirm the latest runs are those in the
   backup. ChromaDB is not in the archive; scheduled jobs index again what it
   held. The hourly `reindex_search` job adds the test results, oldest first and
   up to 5,000 a run; to index all of them now, send
   `POST /api/v1/search/reindex?full=true` as an administrator. Agent memories
   follow in the hourly maintenance run, and knowledge sources in the four-hourly
   re-sync. A Jira, Confluence or URL source is fetched again from where it is,
   so it stays missing while offline mode is on.

Archives written by the Compose `make backup` hold a raw MinIO volume and are
restored with `make restore`. `restore.sh` refuses them.
