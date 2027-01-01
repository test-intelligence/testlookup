# System health page

**Admin → System → System health** (`/settings/system-health`) is one page for an administrator who needs to know whether TestLookup is working and where to look next. It reads what TestLookup already measures and links to the monitoring tools you run. It does not replace them.

Only an administrator can open it. A QA lead who opens the address is told so, and the page requests nothing for them. Anyone below QA lead is sent to **Home**, as on every Admin page.

## What each panel reads

| Panel | Source | Who may read the source |
|---|---|---|
| Status, Dependencies | `GET /health/details` | Any signed-in user |
| Active alerts, Monitoring tools | `GET /api/v1/admin/system-health/signals` | Administrators |
| Ingestion | `GET /health/ingestion` | Any signed-in user |
| Logging | `GET /api/v1/admin/log-levels` | Administrators |

A panel whose read fails says so and offers **Retry**. The other panels still load. **Refresh** reads all of them again.

A value the server could not read is shown as **Not read**. It is never shown as zero. If the health check itself does not answer, Status reads **Unknown** and the Dependencies panel is hidden, because the last answer is no longer current.

## Link your monitoring tools

Set the browser address of each tool in the environment of the API process, then restart it:

```bash
OBSERVABILITY_DASHBOARDS_URL=https://grafana.example.com/d/testlookup
OBSERVABILITY_ALERTS_URL=https://alertmanager.example.com/#/alerts
OBSERVABILITY_LOGS_URL=https://grafana.example.com/explore
OBSERVABILITY_TRACES_URL=https://jaeger.example.com/search
```

- Use the address a person's browser can reach. An address that only resolves inside the cluster or the Compose network will not open.
- Each value must be an `http://` or `https://` address with a host and no user name or password. With any other value the process does not start, and the error names the setting.
- A tool with no address is listed as **Not set**, with the name of its setting.
- TestLookup never fetches these addresses. It only shows them as links, which open in a new tab.

The reference Compose profile publishes Grafana on port 3001 and the Jaeger search page on port 16686 of the host's loopback address. Those addresses work only in a browser on the same host.

## Active alerts

The alert list comes from the Prometheus named by `PROMETHEUS_URL`, the same server **Admin → System → Performance** uses. The page lists the alerts Prometheus reports as firing or pending, firing first and the most severe first. It shows at most 50 and says how many there are in all.

An alert shows its `summary` annotation, or its `description` when it has no summary, and a **Runbook** link when its `runbook_url` annotation is an `http://` or `https://` address without credentials.

The page says *No alert is firing or pending* only when Prometheus answered with an empty list. In every other case it says why there is no list:

| The page says | Cause | What to do |
|---|---|---|
| No Prometheus address is set | `PROMETHEUS_URL` is empty | Set it to your Prometheus, for example `http://prometheus:9090` |
| Offline mode is on | `AI_OFFLINE_MODE=true`, the default, switches off every Prometheus read | Use the Alerts link, or turn offline mode off if your deployment allows outbound reads |
| The address is not one TestLookup will call | The address is link-local, or carries credentials or a fragment | Correct `PROMETHEUS_URL` |
| Prometheus did not answer | No answer within 4 seconds, an error status, a redirect, or a body that is not an alert list | Check Prometheus from the API host. The server log has a `system_health_alerts_failed` line with the error type |

The request follows no redirect and uses no proxy from the environment, so it reaches only the configured address.

Alerts that Alertmanager has silenced or inhibited still appear here, because Prometheus does not know about silences. Use the Alerts link to see what was notified.

## Find one request

A server error in the application shows a **Reference ID**. Search for that ID in the log tool to find the request's log lines, and in the trace tool to find its trace. See [log storage](log-storage.md) and [durable telemetry](durable-telemetry.md).

## Logging

The Logging panel shows the level set at start-up (`LOG_LEVEL`) and each temporary level an administrator set for one logger, with the time it has left. The panel is read-only. To set or clear a temporary level, use the API described in [log storage](log-storage.md).
