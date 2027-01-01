# Upgrade test management from 0.1.1

Version 0.2.0 adds a lot to test management: plan runs, change histories for plans and strategies, baselines, requirement records, folders, custom fields, shared steps and files. This page is the order of work for an install that already has test plans and test cases: try the upgrade on a copy, upgrade, bring in the older data, compare, and turn the new features on.

What each change means for people and scripts is in [UPGRADING.md](../../UPGRADING.md#020). Read that first.

- **Nothing people see changes at the upgrade.** The new features are off on an upgraded install until you turn them on, for all projects or for some.
- **The migrations only add.** They create tables and empty columns. No plan, test case, result or audit record is rewritten.
- **The older data is brought in afterwards**, by background tasks that you start, while people work.

## 1. Back up

Compose:

```bash
make backup
```

Kubernetes, with the [backup component](../../k8s/components/backup/README.md):

```bash
kubectl -n testlookup create job testlookup-backup-before-upgrade --from=cronjob/testlookup-backup
kubectl -n testlookup wait --for=condition=complete job/testlookup-backup-before-upgrade --timeout=30m
kubectl -n testlookup logs job/testlookup-backup-before-upgrade --all-containers
```

The log names the archive. With managed databases, take the provider's snapshots.

If `AUDIT_SEAL_ENABLED` is on, also write down the newest checkpoint of each audit table, and keep it outside the database. After the upgrade it shows that no audit record was changed.

```bash
docker compose exec backend python -m scripts.verify_audit_seal --heads
kubectl -n testlookup exec deploy/testlookup-backend -c backend -- python -m scripts.verify_audit_seal --heads
```

## 2. Try it on a copy

The rehearsal restores the PostgreSQL part of a backup into a second database on the same server and does the whole upgrade there with the new version's code. It upgrades, brings the older data in, compares old and new, checks the audit trail, reads the pages with the new features on, goes back to the old version and upgrades again. After each step it checks that no older row has changed. The live database is not touched and TestLookup keeps running.

It needs free disk space for one more copy of the database, and it reads every row several times, so choose a quiet hour.

| Install | Command |
|---|---|
| Compose, built from a clone | Check out the new version, then `make rehearse-upgrade` |
| Compose, release images by tag | `make rehearse-upgrade TAG=vX.Y.Z` |
| Compose without a clone (`install.sh`, single VM, air-gapped) | See below |
| Kubernetes | `scripts/rehearse-k8s-upgrade.sh testlookup <new backend image> <archive name>` |
| OpenShift | `KCLI=oc REHEARSAL_RUN_AS_USER=none scripts/rehearse-k8s-upgrade.sh testlookup <new backend image> <archive name>` |

On an [install without a clone](deploy-compose.md#on-an-install-without-a-clone), clone the new version next to it and run its script from the install directory. Leave `docker-compose.images.yml` out of `TL_COMPOSE`: it holds the digests of the version that runs now.

```bash
git clone --depth 1 --branch vX.Y.Z https://github.com/test-intelligence/testlookup.git testlookup-new
cd testlookup
TL_COMPOSE="docker compose -f docker-compose.release.yml" BACKUP_DIR="$PWD/backups" TAG=vX.Y.Z bash ../testlookup-new/scripts/ops/rehearse-upgrade.sh
```

On Compose it takes the newest archive in `backups/`; name another one with `FILE=backups/<name>.tar.gz`. The copy is removed at the end. `KEEP=1` (Kubernetes: `REHEARSAL_KEEP=1`) leaves it.

**Managed databases.** Make the copy yourself, on the same server and owned by the same database user, for example with `pg_dump` and `pg_restore`. Its name must contain `rehearsal`. Then run the Kubernetes script without an archive:

```bash
REHEARSAL_DB=testlookup_rehearsal scripts/rehearse-k8s-upgrade.sh testlookup <new backend image>
```

That copy stays; remove it yourself.

**An install that is already past 0.1.1.** An install that follows `main`, or that ran a pre-release, has applied some of these migrations already, and its backup holds rows that the newer version wrote. The rehearsal takes such a copy back to 0.1.1's schema first (`alembic downgrade 0282`, on the copy only) and then rehearses the upgrade from there. Its first lines say so. Going back removes from the copy what the newer version stored, so the rehearsal then proves that the data from 0.1.1 and earlier survives the upgrade; it does not compare what was stored since. If the copy cannot be taken back, it stops at `Go back to release 0.1.1 (0282)` and nothing is rehearsed: use a backup from before the upgrade.

The answer comes last: `REHEARSAL VERDICT: PASS` on Compose, `Rehearsal passed` on Kubernetes. After a failure, the lines above say which step stopped and why. **Do not upgrade after a failure.** Open an [issue](https://github.com/test-intelligence/testlookup/issues) with the output. Read it first: it can name plans and test cases.

## 3. Upgrade

Follow [the supported path](../../UPGRADING.md#the-supported-path) for your install. The migrations run before the new version starts. Restart the workers and Celery beat together with the API, because they have new tasks.

## 4. Bring in the older data

An administrator opens **Admin → System → Data & storage**. The card **Data from earlier versions** has a row for each kind of data:

| Row | What it does | Until then |
|---|---|---|
| **Test plan results** | Puts the results recorded on a plan into a run of that plan, `Imported results`, with every earlier result the audit trail has | The plan shows its newest result, as before. The run is made when somebody next records a result |
| **Test plan history** | Writes the first version of each plan | The history starts at the plan's next change |
| **Test strategy history** | Writes the first version of each strategy | The same |
| **Requirements** | Makes a record for each requirement key that test cases link | The key is listed without a title of its own |

Press **Bring in** in a row. The work runs in the background, a plan or 500 records at a time, and people can go on working. If it is cut off, for example by a restart, the card says so, and **Bring in** goes on where it stopped. Nothing is written twice.

For some results the card may say that only the latest one is known: the audit records of the earlier ones were already deleted by your retention policy.

The same over the API. Without `dry_run=false` each route only counts:

```bash
API="$TESTLOOKUP_URL/api/v1/admin/maintenance"
curl -H "Authorization: Bearer $ADMIN_TOKEN" "$API/data-upgrades"
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$API/backfill-test-plan-runs?dry_run=false"
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$API/backfill-test-plan-baselines?dry_run=false"
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$API/backfill-test-strategy-baselines?dry_run=false"
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" "$API/backfill-requirements?dry_run=false"
```

## 5. Compare

Press **Compare now** on the same card. It checks that each plan shows what its newest run holds, that no recorded result is missing from the runs, that the newest version of each plan and strategy is what it says now, and that each requirement link points to the record of its key. The answer should be **no differences** in every row. **Show differences** names what differs.

The same comparison runs every night at 04:40 UTC. The counter `testlookup_data_parity_checks_total` counts it by `data` and `status` (`clean`, `drift`, `failed`), so you can alert on `status="drift"`.

If something differs, do not turn on the feature it belongs to. Everything the older pages read is still there. Open an [issue](https://github.com/test-intelligence/testlookup/issues) with the differences.

## 6. Turn the features on, one project first

In **Admin → System → Feature flags**, turn a flag on for one project, let the team use it, then turn it on for the rest.

| Flag | Adds | Bring in first |
|---|---|---|
| `test_plan_runs` | **Runs** on a test plan, assignments, files and defects on results | Test plan results |
| `test_case_requirement_traceability` | **Requirements**, the matrix and the links on test cases | Requirements |
| `test_baselines` | **Baselines** | — |
| `test_case_folders` | **Folders** in the test case list | — |
| `test_case_custom_fields` | Fields of your own, and templates | — |
| `test_case_shared_steps` | Shared steps | — |
| `test_case_files` | Files on test cases | — |

The history of plans and strategies has no flag: it is there after the upgrade.

With `test_plan_runs` on, a closed run refuses results. If a script records results on plans, read [what changes for it](../../UPGRADING.md#test-plan-runs-are-off-until-you-turn-them-on-and-older-results-are-kept) before you turn it on.

## 7. Check the audit trail

With `AUDIT_SEAL_ENABLED` on, check every sealed record against its checkpoint. The answer must contain `"intact": true`, and the checkpoints you wrote down in step 1 must still be there.

```bash
docker compose exec backend python -m scripts.verify_audit_seal
kubectl -n testlookup exec deploy/testlookup-backend -c backend -- python -m scripts.verify_audit_seal
```

## Going back

- **From a feature:** turn its flag off. The older pages come back with the newest results, because results are written to both places. What was made with the feature stays and is there again when you turn it on.
- **From the version:** restore the backup from step 1 together with the previous version's images. Work done after the backup is lost. On Compose, [the administration guide](../../user-guide/administration.md#restore--make-restore) has the steps and what to check afterwards; on Kubernetes, the [backup component](../../k8s/components/backup/README.md).
- **By downgrading the schema:** the rehearsal shows that `alembic downgrade 0282` returns every older row as it was. It deletes everything the new version stored: runs, versions, baselines, folders, fields and records. Use it only right after the upgrade, before anybody works with the new version, and with a backup.

## How long it takes

Measured on 4 CPUs with PostgreSQL 16 on the same machine, on data made by version 0.1.1. Take your own numbers from the rehearsal: it prints the time of each step.

| | 120 test cases, 30 plans, 1,044 results | 2,000 test cases, 200 plans, 17,554 results |
|---|---|---|
| Upgrade the schema (31 migrations) | 1.9 s | 2.0 s |
| Bring in the older data | 1 s | 11 s |
| Compare | under 0.1 s | 0.2 s |
| Go back to 0.1.1's schema | 1.5 s | 1.6 s |
| The whole rehearsal, after the restore | 20 s | 50 s |

The schema changes take about the same time on a large database, because they rewrite no row; the indexes on existing tables are built without blocking writes.

## What comes one version later

The results that plans hold themselves (`test_plan_items.execution_status` and the columns beside it) are written along with the runs in this version, so that you can go back. A later version removes them, and with them `PATCH /api/v1/test-management/plans/{plan_id}/items/{item_id}/execute`. That upgrade will not start while the comparison finds a difference or plans are left to bring in. Until then, bring the older data in, and move scripts to `POST /api/v1/test-management/plan-runs/{plan_run_id}/items/{run_item_id}/results`.
