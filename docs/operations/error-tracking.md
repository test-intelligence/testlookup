# Error tracking

Logs record every unhandled error as one line among many. An error tracker groups the same error into one issue, counts how often it happened, shows when it first and last appeared and in which version, and keeps the stack with the source lines around it. The optional error-tracking overlay does that for unhandled API errors and failed Celery tasks, with [GlitchTip](https://glitchtip.com) as the server.

It is off by default and has three parts, all of which are needed:

| Part | What to do |
| --- | --- |
| The client inside the backend image | Build the image with `INSTALL_ERROR_TRACKING=1`. |
| The switch and the project address | Set `ERROR_TRACKING_ENABLED` and `ERROR_TRACKING_DSN`. The overlay sets the first; you supply the second after creating a project. |
| A server to store the errors | The overlay runs GlitchTip and a PostgreSQL database of its own. |

With any part missing the application starts and runs exactly as before.

The client speaks the Sentry event protocol, so `ERROR_TRACKING_DSN` can instead name a project on another server that accepts it. In that case skip the overlay and set the two backend settings yourself.

## What is reported

Two kinds of failure, each at the one place the application already handles it:

- An API request that ends in an unhandled error (a 500 response).
- A Celery task that ends in an error it will not retry.

Errors the application answers on purpose, such as a 404, a 422 or a refused login, are not reported. Neither are errors in the scheduler (beat), the MCP server or the browser. Browser errors have [their own dashboard](browser-telemetry.md).

## What one event holds

- The exception's type and its message.
- The stack: function, file and line, with five source lines either side. The source is TestLookup's and its libraries'.
- The application version, the environment and the role (`api` or `worker`).
- For a request: `request_id`, the route template (for example `/api/v1/runs/{run_id}`, never the real address), the method, and the trace id when tracing is on.
- For a task: the task's name and id.

It holds no request body, header, cookie, query string, user, IP address, local variable, task argument or host name. The client's own collectors are all switched off; the event is built from the values above and nothing else, and a last step before sending removes any other section.

An exception's message is sent as written. Most messages name a condition, but a message that quotes a value would carry that value. Set `ERROR_TRACKING_SEND_MESSAGES=false` to send the type and the stack without the message.

## Find the error a user reports

A 500 response carries an `X-Request-ID` header, and the page shows it as the reference to quote. The same value is the `request_id` tag of the event. In GlitchTip, search the project's issues for `request_id:<value>`. The tag `trace_id` is the trace to open in Jaeger, and the same request id finds the log lines.

## Turn it on with Docker Compose

1. Build the backend image with the client. All backend services share the image:

   ```bash
   docker compose -f docker-compose.yml build --build-arg INSTALL_ERROR_TRACKING=1 backend worker worker-children
   ```

2. Add two secrets to `.env`. Generate each one, for example with `openssl rand -hex 32`:

   ```bash
   GLITCHTIP_SECRET_KEY=<random value>
   GLITCHTIP_DB_PASSWORD=<another random value>
   ```

3. Start the stack with the overlay:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.error-tracking.yml up -d
   ```

   The API and the workers log `error_tracking_not_started` with reason `no_dsn`. That is expected until step 5.

4. Open `http://localhost:8003`, register the first account, create an organisation and a project (platform: Python). Sign-up closes after the first account; create it straight away.

5. Copy the project's DSN from its settings page. It reads `http://<key>@localhost:8003/<id>`, which is the address for a browser. The application reaches the server inside the Compose network, so change the host and port to `glitchtip:8000` and put the result in `.env`:

   ```bash
   ERROR_TRACKING_DSN=http://<key>@glitchtip:8000/<id>
   ```

6. Run the command of step 3 again. Each API worker and task process logs `error_tracking_started`.

The overlay does not need `docker-compose.monitoring.yml` or `docker-compose.telemetry.yml` and works with either. Remove the overlay file from the command to stop reporting; the stored errors stay in the `glitchtip-postgres-data` volume until you remove it.

The images TestLookup publishes do not contain the client. To report from a release installation, build the backend image from the release tag with `--build-arg INSTALL_ERROR_TRACKING=1` and point `docker-compose.release.yml` at your image.

## Settings

Backend settings, read by the API and the workers:

| Setting | Default | Meaning |
| --- | --- | --- |
| `ERROR_TRACKING_ENABLED` | `false` | Start the client in each API worker and each Celery task process. |
| `ERROR_TRACKING_DSN` | unset | `http(s)://<key>@host[:port]/<project id>`. Anything else is refused. The DSN holds the project's key: keep it out of files you share. |
| `ERROR_TRACKING_SAMPLE_RATE` | `1.0` | Share of errors reported, from 0.0 to 1.0. |
| `ERROR_TRACKING_SEND_MESSAGES` | `true` | `false` sends an exception's type and stack without its message. |

Read by `docker compose` for the overlay:

| Variable | Default | Meaning |
| --- | --- | --- |
| `GLITCHTIP_SECRET_KEY` | none, required | Signs GlitchTip's sessions. |
| `GLITCHTIP_DB_PASSWORD` | none, required | Password of GlitchTip's own database. |
| `ERROR_TRACKING_DSN` | empty | Passed to the three backend services. |
| `ERROR_TRACKING_SAMPLE_RATE`, `ERROR_TRACKING_SEND_MESSAGES` | `1.0`, `true` | Passed to the three backend services. |
| `ERROR_TRACKING_RETENTION_DAYS` | `30` | How long GlitchTip keeps events. |
| `GLITCHTIP_DOMAIN` | `http://localhost:8003` | The address a browser uses for GlitchTip. It appears in links and in the DSN the page shows. |
| `GLITCHTIP_EMAIL_URL` | `consolemail://` | Where GlitchTip sends mail. The default prints it to the container log and sends nothing. |
| `GLITCHTIP_FROM_EMAIL` | `errors@localhost` | Sender address of that mail. |
| `MONITORING_PUBLISH_ADDR` | `127.0.0.1` | Host address GlitchTip's page is published on, port 8003. Shared with the monitoring overlay. |

Build argument of the backend image:

| Argument | Default | Meaning |
| --- | --- | --- |
| `INSTALL_ERROR_TRACKING` | `0` | `1` installs the client from `backend/requirements-error-tracking-lock.txt`, a hashed lock. Its two dependencies are pinned at the versions the application already installs. |

## Check that it is running

Each reporting process logs `error_tracking_started` once, with its role. If reporting was asked for but did not start, the process logs `error_tracking_not_started` once with a reason:

| Reason | Cause |
| --- | --- |
| `client_not_installed` | The image was built without `INSTALL_ERROR_TRACKING=1`. |
| `no_dsn` | `ERROR_TRACKING_DSN` is empty. |
| `invalid_dsn` | The DSN is not of the form above. The DSN itself is never logged. |
| `client_error` | The client raised while starting. The log line names the type of the error. |

A client that cannot reach its server does not affect requests or tasks. It queues up to 100 events in memory and drops the rest. A failure while reporting is logged as `error_tracking_capture_failed` and the original error is handled as usual.

## Alerts and mail

GlitchTip can mail a project's members when a new issue appears. With the default `GLITCHTIP_EMAIL_URL` that mail is only printed to the container log, including the confirmation mail of the first account. Set `GLITCHTIP_EMAIL_URL` to your mail server (`smtp://user:password@host:port`) to send it. The alerts for rates and thresholds stay where they are, in [Prometheus and Alertmanager](alert-routing.md).

## Cost and limits

- Reporting adds work only when an error happens. Its effect on latency has not been measured.
- GlitchTip is limited to one processor and 768 MB of memory, its database to one processor and 512 MB. Idle, the two used about 165 MB and 70 MB.
- GlitchTip's container can reach other hosts, because the network that carries its published port is not private. Its uptime monitoring, log intake, admin pages, API description and MCP endpoint are switched off.
- Until the first account exists, anyone who can open the page can create it. The page is published on loopback only; do not change `MONITORING_PUBLISH_ADDR` before that account exists, and put a TLS proxy in front before you publish it more widely.
- GlitchTip's database is not part of TestLookup's backup. Back up the `glitchtip-postgres-data` volume if the history matters to you.
- The offline bundle does not contain this overlay. A bundle built with telemetry lists the GlitchTip and PostgreSQL images among its external prerequisites; you need them only if you add error tracking yourself.
- Kubernetes, K3s and OpenShift manifests for the server are not included. Set the backend settings on the API and worker deployments, build the image with the client, and run GlitchTip yourself.

## What the overlay starts

Two containers, from images pinned by digest in [`image-lock.json`](../../infra/monitoring/glitchtip/image-lock.json):

- `glitchtip`: the web page, the event intake and its background work in one process. MIT licence.
- `glitchtip-postgres`: its database, with no host port, on a private network that only GlitchTip joins.

Both run with a read-only root file system and no Linux capabilities. The API and the workers reach GlitchTip on a second private network and cannot reach its database. The client inside the backend image is `sentry-sdk`, MIT licence.

## Checked

The backend's error-tracking module was run with the client (3.1.0) on Python 3.14 against the pinned GlitchTip (7.0.3) and PostgreSQL images, started with the overlay's settings and confinement. An API error and a task error each arrived as one issue with the tags above. The bytes sent were captured and searched for a local variable, a function argument, a tag outside the allowed list and the machine's host name; none was present. The overlay was rendered with the source and release Compose files, with and without the telemetry overlay, and passed the repository's infrastructure policy in all four.

Not checked: the overlay running under Docker Compose with the full application, the first-account pages in a browser, GlitchTip's mail, and the effect on request latency.
