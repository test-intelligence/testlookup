# Outside-in probes

The application's own metrics are produced inside its processes. They cannot show that the API or the UI answers a request that arrives over the network: a process can report healthy numbers while a proxy, a certificate, DNS or the container network stops every caller. A probe makes that request from outside the process and records whether it worked.

This is an opt-in overlay for the Docker Compose monitoring stack. It adds the Prometheus [blackbox exporter](https://github.com/prometheus/blackbox_exporter), pinned by digest in `infra/monitoring/blackbox/image-lock.json`.

On Kubernetes the overlay is not installed. The four alert rules are still in the generated `PrometheusRule`, and cannot fire until something scrapes a blackbox exporter under a job name that starts with `testlookup-probe`.

## Turn it on

```sh
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml -f docker-compose.probes.yml up -d
```

Three probes run without further set-up, each every 30 seconds from inside the compose network:

| `probe` | Request | What a failure means |
|---|---|---|
| `api-ready` | `GET http://backend:8000/health/ready` | The API is not accepting work: it is down, or a dependency its readiness check needs is. |
| `api-version` | `GET http://backend:8000/health/version` | The API process does not answer at all. This route needs no dependency. |
| `ui` | `GET http://frontend:3000/` | The web server that serves the UI does not answer. |

A probe succeeds on status 200 within 5 seconds. A redirect counts as a failure for these three.

`api-ready` failing while `api-version` succeeds means the process is up and a dependency is not; `/health/details` names it.

## Probe the address people use

The three built-in probes stay inside the compose network, so they do not pass through your reverse proxy, TLS or DNS. To cover those, list the public addresses:

1. Copy `infra/monitoring/blackbox/site-targets/public.yml.example` to `public.yml` in the same directory and replace the URLs. Files there are ignored by git, because they name your addresses. To keep them elsewhere, set `PROBE_SITE_TARGETS_DIR` to that directory.
2. Prometheus reads the directory every 5 minutes; no restart is needed.

These run every 60 seconds. The address must be HTTPS with a certificate that verifies, may redirect, and must end at status 200 within 10 seconds. They are also the only probes that give certificate expiry.

The exporter requests whatever URL it is given, from inside your network. It has no host port for that reason; only Prometheus reaches it. Do not publish port 9115.

## Where to look

The **Alert signals** dashboard has a row "Outside-in probes" with the result, the duration by phase, and days left on each certificate.

To see why one probe fails, ask the exporter for its debug output from a container on the compose network:

```sh
docker compose exec prometheus wget -qO- 'http://blackbox-exporter:9115/probe?module=http_internal_200&target=http://backend:8000/health/ready&debug=true'
```

The output lists each step (resolve, connect, TLS, status, body) and the one that failed.

## Alerts

### TestLookupProbeFailing

A probe has failed for two minutes. Critical.

1. Read the `probe` and `instance` labels: they say which request fails.
2. Run the debug request above for that module and target. The failing step is usually one of: name does not resolve, connection refused or timed out, certificate does not verify, status other than 200.
3. For `api-ready`, open `/health/details` to see which dependency is down. For `ui`, check the frontend container. For a public probe that fails while the built-in ones pass, the fault is between the user and the containers: proxy, TLS or DNS.

### TestLookupProbeSlow

A probe succeeds but has averaged over two seconds for ten minutes. Warning.

Open "Probe duration by phase". Time in `resolve` points at DNS, `connect` at the network or a saturated listener, `tls` at the proxy, `processing` at the application itself; for that last case the API latency panels and traces say which route.

### TestLookupProbeCertificateExpiring

The certificate served at a public address has under 14 days left. Warning.

Renew it, or find out why automatic renewal did not run. After expiry every browser and API client refuses the connection, and `TestLookupProbeFailing` fires for that probe.

### TestLookupProbeExporterDown

Prometheus has not reached the exporter for five minutes, so no probe is running. Warning.

`TestLookupProbeFailing` cannot fire while this does: a missing result is not a passing one. Check the `blackbox-exporter` container and its log.
