# Alert runbooks

Every alert in `infra/monitoring/prometheus-rules/testlookup-alerts.yml` carries a `runbook_url` annotation. An alert with a page of its own links to that page (see [Alerts documented elsewhere](#alerts-documented-elsewhere)). Every other alert links to its section here.

Each section says what the rule measures, what usually causes it, and what to look at first. The thresholds are the rule's own; if you change a rule, change its section.

## Where to look

These are the same for most alerts.

- **Health:** `GET /health/ready` answers for the critical dependencies and `GET /health/details` lists every dependency with its own status.
- **Metrics:** the Grafana dashboard **TestLookup — Overview** has a row per area named below. **TestLookup — Alert signals** graphs every other signal an alert reads; each of its panels names the alert it explains.
- **In the application:** an administrator can open [Admin → System → System health](system-health.md) for the dependency checks, the alerts Prometheus holds now and links to the tools below.
- **Logs:** application logs are JSON and carry `request_id`. [Persistent application logs and trace correlation](log-storage.md) explains the labels and safe queries.
- **One request:** a server-error message in the app ends with a Reference ID. That is the request's `X-Request-ID`, and it is the `request_id` in the logs.
- **Traces:** see [Persistent Jaeger reference](persistent-jaeger.md).
- **Who is told:** [Alert delivery and recovery notifications](alert-routing.md).

## Alert delivery

### TestLookupAlertmanagerDown

Prometheus has not been able to scrape the configured Alertmanager for two minutes. Alerts may be firing with nobody told.

1. Check that the Alertmanager process or container is running and that its metrics port answers from Prometheus.
2. Check the independent heartbeat receiver. If heartbeats stopped, delivery is down and not only the scrape.
3. After recovery, confirm a heartbeat arrives again before you rely on notifications.

Set-up and receivers: [alert-routing.md](alert-routing.md).

### TestLookupAlertmanagerNotificationsFailing

`alertmanager_notifications_failed_total` rose in the last five minutes: a receiver refused or did not answer.

1. Read the Alertmanager log for the receiver name and the error.
2. Check the receiver's credentials, its address and any rate limit on its side.
3. Confirm delivery through the independent receiver once it is fixed.

### TestLookupAlertmanagerConfigReloadFailed

Alertmanager rejected its newest configuration and is still running the previous one. New routes or receivers are not active.

1. Read the Alertmanager log for the validation error.
2. Correct the configuration and reload.
3. Check that `alertmanager_config_last_reload_successful` is 1 again.

## Application

### TestLookupBackendDown

Prometheus could not scrape the API for one minute. Either the API is down or Prometheus cannot reach it.

1. Request `GET /health/live` from outside the monitoring stack. If it answers, the problem is the scrape path, not the API.
2. If it does not answer, check whether the process or pod is running and read its last log lines for a start-up failure.
3. After it is back, check `GET /health/ready`, since a process can start while a critical dependency is still unavailable.

### TestLookupOperationalCollectionStale

The API answers its scrape, but one of its collectors (the `collector` label) could not read a fresh snapshot for two minutes. The gauges that collector fills are old and must not be trusted.

1. Search the API logs for `metric_collection_failed` with that collector name. The log line names the cause.
2. Check the dependency that collector reads: the database for outbox and schedule collectors, Redis/Valkey for the queue and memory collectors.
3. Alerts that depend on this collector stay silent while it is stale, so treat their silence as unknown, not as healthy.

### TestLookupDownstreamOutboxFailed

At least one row of post-ingestion work (the `operation` label) has used all its retries. An empty queue and a successful task do not mean this work was done.

1. Read the failed rows' recorded error in the `run_downstream_outbox` table to find the cause.
2. Fix the cause first. Replaying before that only fails again.
3. Complete the rows with `POST /api/v1/admin/maintenance/outbox/requeue`. It sends their notifications and starts their AI pipelines now, even for an old run.
4. When the work should not run any more, dismiss the rows with `POST /api/v1/admin/maintenance/outbox/dismiss` and a reason. Do not delete failed rows. Both calls are in [integrations.md](integrations.md).

Rows of an archived project and dismissed rows are not counted.

### TestLookupDownstreamOutboxOverdue

Post-ingestion work is more than five minutes past its stored retry time or lease deadline. Work scheduled for later does not count.

1. Check that the `relay_run_downstream_outbox` schedule is running and that a worker consumes the default queue.
2. Check worker health: [TestLookupCeleryWorkerDown](#testlookupceleryworkerdown) and the queue alerts in [celery-queue-monitoring.md](celery-queue-monitoring.md).
3. If workers are healthy, look for one long-running task holding the lease.

### TestLookupHighErrorRate

More than 5% of all API requests returned a 5xx status for two minutes.

1. Open **HTTP 5xx Error Rate** and **Request Rate by Endpoint** on the Overview dashboard to see whether one route or all routes are failing.
2. All routes failing usually means a dependency: check `GET /health/details`.
3. One route failing usually means a defect or a bad release. Find an example by its Reference ID in the logs and read the exception.
4. If it began with a deploy, compare `GET /health/version` with the release you expected.

### TestLookupSlowRequests

The 95th percentile of all API response times has been over five seconds for three minutes.

1. Open **HTTP Latency Percentiles** to see when it began.
2. Check the database pool ([db-pool-metrics.md](db-pool-metrics.md)); requests waiting for a connection are the usual cause.
3. Check whether a per-route alert below is also firing; it names the slow route.

### TestLookupAIPipelineFailures

More than five AI analyses failed in ten minutes.

1. Open the **AI Pipeline** row on the Overview dashboard, and the **Failed Agent Steps** panel to see which stage fails.
2. Check the model service: [TestLookupLLMCircuitBreakerOpen](#testlookupllmcircuitbreakeropen) fires when it is the cause.
3. Read the worker logs for the failing run.

Ingestion does not depend on analysis, so runs still upload.

### TestLookupLLMCircuitBreakerOpen

The circuit breaker in front of the model service opened in the last five minutes. Calls are refused at once until it closes, so analysis is degraded.

1. Check that the configured model service is running and reachable from the workers.
2. Open **LLM Inference Latency**; a slow service trips the breaker as surely as a stopped one.
3. The breaker closes by itself when calls succeed again. No restart is needed.

### TestLookupCeleryWorkerDown

Prometheus could not scrape a worker for two minutes. Background work (ingestion, analysis, notifications) may be delayed.

1. Check whether the worker process or pod is running and read its last log lines.
2. Check that it can reach the broker.
3. Check for a backlog: [celery-queue-monitoring.md](celery-queue-monitoring.md). Launch and readiness are in [worker-readiness.md](worker-readiness.md).

### TestLookupTooManyActivePipelines

More than 20 analysis pipelines have been active at once for five minutes. That is either a real burst of uploads or pipelines that never finish.

1. Open **Active Pipeline Runs** and **AI Pipeline Completions (5m)**. Completions keeping pace means a burst; flat completions means stuck pipelines.
2. For stuck pipelines, check the model service and [TestLookupAgentPipelineOverdue](#testlookupagentpipelineoverdue).

### TestLookupAgentPipelineOverdue

The oldest analysis in progress is past its configured deadline plus grace. The collector has already subtracted both, so any value above zero is a pipeline that should have ended.

1. Check worker health and whether the worker that held the run was restarted.
2. Check that retries are being scheduled: a backlog on the worker queues delays them.
3. Read the worker logs for that run.

### TestLookupAgentDLQNotEmpty

At least one task or live event used all its retries and is waiting in the dead-letter store.

1. An instance administrator lists the entries with `GET /api/v1/admin/dlq`. Each entry has the task and the last error.
2. Fix the cause, then replay with `POST /api/v1/admin/dlq/{entry_id}/replay`. Only these can be replayed: `ingest_test_run`, `run_agent_pipeline` and `generate_run_compare_report`.
3. Everything else can only be dismissed: a live event (its entry has a `source_stream`) and a live-session save (`persist_live_session`). Use `POST /api/v1/admin/dlq/{entry_id}/dismiss` with a reason. It also serves for a task that should not run again. For a `persist_live_session` entry, `entry_id` is its `task_id`.

The alert clears when every entry is replayed or dismissed.

### TestLookupPendingReviewStale

The oldest AI report waiting for a person's review is more than 24 hours old. Nothing is broken; work is waiting. Reports of archived projects are not counted.

1. Open the review queue in the app and see how many reports are waiting and for which projects.
2. Check that those projects have a reviewer who is available.

### TestLookupFinalizeStepFailing

A step that runs after ingestion (the `step` label) failed at least once in 30 minutes. Runs still upload, but what that step maintains may have stopped updating.

1. Search the worker logs for the step name to read the exception.
2. Check whether it fails on every run or on one project's runs.
3. After a fix, the next successful run of the step clears the alert within 30 minutes.

### TestLookupLiveEventArchiveFailing

More than ten live events in 15 minutes could not be copied to the MongoDB audit trail. Live ingestion is unaffected, which is why nothing else reports it.

1. Check MongoDB in `GET /health/details`.
2. Read the API logs for the archive error.
3. Record the window: the audit trail has a gap for that period.

## Background tasks

### TestLookupTaskLatencyHigh

For one task (the `task_name` label) the 99th percentile of run time has been over two minutes for five minutes.

1. Decide whether that task is expected to be long. Analysis tasks that call a model can be.
2. Otherwise check what it waits for: the database pool, the model service, or object storage.
3. Open **Celery Tasks (5m)** to see whether throughput fell at the same time.

## Hosts and infrastructure exporters

These read the site's own host and PostgreSQL exporters. Set-up, required samples and trust are in [infrastructure-exporters.md](infrastructure-exporters.md). The Overview dashboard has an **Infrastructure exporters** row.

### TestLookupDiskSpaceLow

The root filesystem of a host (the `instance` label) has had less than 10% free for ten minutes. A full disk stops the database and the object store from writing.

1. On that host, find what is using the space: container images and logs, database files, and the installation's data volumes are the usual ones.
2. Free or add space before it reaches zero. Do not delete database or object-store files to make room.
3. If the host is monitored by a platform team as well, agree who owns this alert so it is handled once.

### TestLookupOOMKillDetected

The Linux kernel on a host killed a process for lack of memory in the last five minutes.

1. Read the kernel log on that host to see which process was killed.
2. Check whether a TestLookup service restarted at that time. A killed worker loses the task it was running, so check that run afterwards.
3. Compare the service's memory limit with what it uses. Repeated kills of the same service mean the limit is too low or the work is too large for it.

### TestLookupInfrastructureExporterUnavailable

An exporter the site declared (the `telemetry_role` and `instance` labels) has had no healthy scrape for two minutes. The host or database it watches may be fine; you have lost sight of it.

1. Check that the exporter is running and listening on its private address.
2. Check the path from Prometheus: private routing, the client certificate and the certificate name.
3. If the target was removed on purpose, remove it from the site file and regenerate the configuration, or the alert stays.

### TestLookupInfrastructureExporterSignalMissing

An exporter answers its scrape, but a sample this installation requires (the `signal` label) is absent for five minutes.

1. Check which collectors the exporter runs. The required samples per role are listed in [infrastructure-exporters.md](infrastructure-exporters.md).
2. Check metric filters on the exporter and in the scrape configuration.
3. For `database_max_connections`, check the monitoring login's grants.

### TestLookupPostgresExporterDatabaseUnavailable

A PostgreSQL exporter answers, but reports that it cannot connect to its database (`pg_up` is 0) for two minutes.

1. Check whether the application can reach the database: `GET /health/ready`. If it cannot, this is a database outage.
2. If the application is healthy, the fault is the exporter's own connection: its monitoring account, its password or certificate, or TLS to the database.

## Per-route response time

Each of these rules compares one route's 95th percentile over five minutes with that route's budget, and fires after five minutes over. The budgets are the ones the load tests assert. The Overview dashboard's **SLO Compliance** row has a panel per route, named after the rule's `slo` label.

For any of them, check first whether several fire together. Several at once means a shared cause, usually the database pool ([db-pool-metrics.md](db-pool-metrics.md)) or the database itself. One alone points at that route.

### TestLookupSLOProjectListSlow

`GET /api/v1/projects` is over 200 ms. Check the database pool, then the cache of the projects a user may see.

### TestLookupSLORunListSlow

`GET /api/v1/runs` is over 250 ms. Check the database pool, then that the indexes the run list query uses are present after a migration or restore.

### TestLookupSLORunDetailSlow

`GET /api/v1/runs/{run_id}` is over 250 ms. The time includes the access check for the run, so look at the project membership query as well as the run read.

### TestLookupSLORunIntelligenceSlow

`GET /api/v1/runs/{run_id}/intelligence` is over 800 ms. The budget is wide because an uncached read computes the whole result. A sustained breach means the cache is being missed repeatedly or the store behind it is slow.

### TestLookupSLOSearchSlow

`GET /api/v1/search` is over 300 ms. Check that the trigram indexes on test case name, suite and error text exist; without them the search scans.

### TestLookupSLOFlakyCoachSlow

`GET /api/v1/projects/{project_id}/flaky-coach` is over 600 ms. The first read for a project fills a cache and later reads are fast, so a sustained breach means the cache is filled on every request.

### TestLookupSLOHealthDetailsSlow

`GET /health/details` is over 2.5 s. Each optional dependency probe is limited to 1.5 s, so this means PostgreSQL, MongoDB or Redis/Valkey is itself slow to answer. Treat it as an early sign of a dependency problem.

### TestLookupSLOChartDataSlow

`GET /api/v1/analytics/chart-data` is over 1.5 s. Open the **Analytics & charts** row: cache hit ratio, miss p95 by route, and timeouts and errors. Then check the database pool; heavy uncached reads queue for connections.

### TestLookupSLOAnalyticsHeatmapSlow

`GET /api/v1/analytics/heatmap` is over 800 ms. The 90-day suite heatmaps are the heavy ones. Check the analytics cache hit ratio and the database pool.

### TestLookupSLOChartRowsSlow

`GET /api/v1/analytics/chart-data/rows` is over 300 ms. One read normally takes about 10 ms, so a sustained breach is this route queueing behind heavy chart reads, or a missing index on the rows query.

## Features

### TestLookupWebhookDeliveryFailureRate

More than 5% of outbound webhook delivery attempts ended in failure over 15 minutes. A receiver that fails and then succeeds on retry does not count.

1. Open **Admin → Integrations → Outbound webhooks** and read the delivery history for the failing subscription and its last error.
2. A steady 4xx means the receiver rejects the request: its address, secret or expected format changed.
3. Pause the subscription until the receiver is fixed, then replay the failed deliveries. Details: [integrations.md](integrations.md).

### TestLookupCompliancePackGenerationErrors

More than three compliance packs failed with an internal error in an hour. "The release has no linked run" and "the feature is off" are separate results and do not count.

1. Search the logs for `compliance_pack_generated` to read the error.
2. Check object storage in `GET /health/details`; a failed write is the most common cause.
3. Ask the person who requested the pack to generate it again after the fix.

## Alerts documented elsewhere

| Alerts | Page |
|---|---|
| `TestLookupTelemetryContractMissing`, `TestLookupExpectedRoleUnavailable`, `TestLookupRequiredTelemetryMissing` | [telemetry-contract.md](telemetry-contract.md) |
| `TestLookupWatchdog`, `TestLookupCredentialRefusalsHigh`, `TestLookupPermissionRefusalsHigh`, `TestLookupRevocationStoreUnavailable` | [alert-routing.md](alert-routing.md) |
| `TestLookupDBPoolExhausted` | [db-pool-metrics.md](db-pool-metrics.md) |
| `TestLookupProbeFailing`, `TestLookupProbeSlow`, `TestLookupProbeCertificateExpiring`, `TestLookupProbeExporterDown` | [synthetic-probes.md](synthetic-probes.md) |
| `TestLookupRedisMemoryHigh`, `TestLookupRedisMemoryLimitMissing` | [dependency-metrics.md](dependency-metrics.md) |
| `TestLookupCeleryQueueBacklog`, `TestLookupChildQueueNoHealthyTarget`, `TestLookupChildQueueNoProgress` | [celery-queue-monitoring.md](celery-queue-monitoring.md) |
| `TestLookupFlakyQuarantineMaintenanceFailing`, `TestLookupPerfBaselineRefreshFailing` | [scheduled-maintenance.md](scheduled-maintenance.md) |
| `TestLookupWeeklyDigestDeliveryOverdue`, `TestLookupWeeklyDigestScheduleMissing` | [weekly-digest-observability.md](weekly-digest-observability.md) |
| `TestLookupBackupJobFailed`, `TestLookupBackupStale` | [k8s/components/backup/README.md](../../k8s/components/backup/README.md) |
| `TestLookupPipelineEventDeliveryFailed`, `TestLookupPipelineEventBacklogStale`, `TestLookupPipelineEventCapacityHigh`, `TestLookupPipelineEventAdmissionRefused` | [pipeline-event-delivery.md](pipeline-event-delivery.md) |
