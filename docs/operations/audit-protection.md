# Protection of audit records in the database

TestLookup adds audit records and never changes them. Somebody with access to the database still can. An administrator can have PostgreSQL refuse those changes too, whoever sends them. The protection is **off** until you turn it on, and an upgrade does not turn it on.

## What is protected

| Records | Tables |
|---|---|
| Audit records | `settings_audit_log`, `access_audit_logs`, `test_case_audit_logs`, `identity_events` |
| Electronic signatures | `test_signatures` |
| Signed checkpoints of the audit tables | `audit_checkpoints`, `audit_prunings` |
| Saved versions | `test_case_versions`, `test_plan_versions`, `test_strategy_versions` |

With the protection on, the database refuses `UPDATE`, `DELETE` and `TRUNCATE` on these tables with the message `UPDATE on test_case_audit_logs refused: TestLookup protects its audit records and saved versions`. New records are written as before. The saved versions go with their test case, plan or strategy, so the database also refuses to delete one of those that has versions.

TestLookup's own work goes on without a change:

- **Retention** still removes records that have reached the age your [retention policies](../../user-guide/administration.md) set.
- **A full project reset** still removes the project's test cases, plans and strategies with their versions. The audit records stay.
- **A test plan without results** can still be deleted, with its versions.
- **A deleted account or project** still leaves its records behind, without the link to it. The name in the record stays.
- **The label of a test case version** can be set once.
- **An upgrade** can still change these tables.

## Turn it on or off

In the app: **Admin → Security & access → Audit dashboard**, the card **Protection in the database**. Only an administrator who is signed in can change it; an API key can read the state and not change it.

On the command line:

```bash
docker compose exec backend python scripts/audit_protection.py status
docker compose exec backend python scripts/audit_protection.py on --operator lena
docker compose exec backend python scripts/audit_protection.py off --reason "Repair of a wrong import" --operator lena
```

On Kubernetes, start each command with `kubectl -n testlookup exec deploy/testlookup-backend -c backend --` instead of `docker compose exec backend`. `status` ends with 0 when the protection is on and with 1 when it is not, so a monitoring job can use it.

The API is `GET` and `PUT /api/v1/settings/audit-protection` with `{"enabled": false, "reason": "…"}`. Turning the protection off needs a reason. Each change is a record in the settings audit log with the person, the time and the reason, under the key `audit_protection`.

Turning it on or off takes a moment on a database of any size: it changes no records. It has to wait for writes to the audit tables that are open at that moment. When it cannot get through, it changes nothing and says that the tables are in use.

## What it costs

- **A repair by hand needs the protection off first.** That is the point of it. Turn it off with the reason, do the repair, and turn it on again. While it is off, nothing is protected.
- **Going back to an older version of TestLookup.** An older version does not tell the database what it is doing, so its retention purge and its project reset are refused. If you start older images on the same database, turn the protection off before. A backup taken before the upgrade has no protection in it, and needs nothing.
- **Tools that delete rows directly.** A script of your own that deletes test cases or audit records in the database is refused too. Use the API.
- **The owner of the tables.** The change has to be made by the database user that owns the tables. In the installations we ship, that is TestLookup's own user. If you run the application as another user, run the script with a `DATABASE_URL` for the owner.

A backup keeps the state: a restored database has the protection if the original had it.

## What it does not do

It stops mistakes, faulty code and statements typed into the wrong window. It does not stop somebody who has the database password of the tables' owner and wants to get past it, because an owner can switch the protection off in the database. A session that can write to these tables can also claim to be one of TestLookup's own removals.

Switching it off does not go unnoticed. The hourly maintenance task compares the database with what an administrator chose. If the protection was switched off in the database, the card says so, and the settings audit log gets one record `found_off` that names the tables. It cannot say who did it.

To show afterwards that a record was changed or removed, turn on `AUDIT_SEAL_ENABLED` as well: signed checkpoints over the audit tables, checked under **Admin → Security & access → Audit dashboard → Check of the audit records**, with `testlookup audit verify` or with `scripts/verify_audit_seal.py`. To keep a copy that nobody with access to this database can reach, send the records elsewhere with `AUDIT_STREAM_URL`. Both are in [Configuration](configuration.md).

## Look at it in the database

The protection is two triggers on each table, `audit_protection_row` and `audit_protection_truncate`, made by migration `0314` and switched off there. `O` in this list means on, `D` means off:

```sql
SELECT tgrelid::regclass AS table_name, tgname, tgenabled
FROM pg_trigger WHERE tgname LIKE 'audit_protection_%' ORDER BY 1, 2;
```

Logical replication is not affected: a subscriber applies the changes of the original.
