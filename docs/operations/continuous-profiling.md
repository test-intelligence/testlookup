# Continuous profiling

Metrics say that a request or a task was slow. Traces say which step was slow. A profile says which function, on which line, the processor time went to. The optional profiling overlay records that all the time, for the API workers and the Celery task processes, so the profile of a slow period already exists when someone goes looking.

It is off by default and has three parts, all of which are needed:

| Part | What to do |
| --- | --- |
| The client inside the backend image | Build the image with `INSTALL_PROFILING=1`. |
| The switch and the server address | Set `PROFILING_ENABLED` and `PROFILING_SERVER_ADDRESS`. The overlay does this. |
| A server to store the profiles | The overlay runs [Grafana Pyroscope](https://github.com/grafana/pyroscope) for the Compose monitoring stack. |

With any part missing the application starts and runs exactly as before.

## What a profile holds

The client samples the Python stacks of its own process, 100 times a second by default, and uploads a summary every ten seconds. A profile holds function names, file names and line numbers of TestLookup and of the libraries it uses. It holds no arguments, no local variables and no request, task or test data.

Each process sends three fixed labels: the service (`testlookup-api` or `testlookup-worker`), the application version and the environment. There is no label per request, user, project or process, so the number of stored series does not grow with traffic.

Only processor time is recorded. Memory profiles are not enabled.

## Turn it on with Docker Compose

Build the backend image with the client. All backend services share the image, so one build covers the API and both workers:

```bash
docker compose -f docker-compose.yml build --build-arg INSTALL_PROFILING=1 backend worker worker-children
```

Then add the overlay after the monitoring file:

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml \
  -f docker-compose.profiling.yml up -d
```

The overlay works with or without `docker-compose.telemetry.yml`. Remove the overlay file from the command to stop profiling; the stored profiles stay in the `pyroscope-data` volume until you remove it.

The images TestLookup publishes do not contain the client. To profile a release installation, build the backend image from the release tag with `--build-arg INSTALL_PROFILING=1` and point `docker-compose.release.yml` at your image.

## Read a profile

Open Grafana, choose **Explore**, and pick the **Pyroscope** data source the overlay adds. Select the service `testlookup-api` or `testlookup-worker` and the profile type `process_cpu`. The flame graph shows the share of processor time by function for the time range you chose. Narrow the range to the minutes when the latency dashboard or an alert showed a problem.

Profiles uploaded in the first minutes after the server starts can take about five minutes to appear. After that they appear within seconds.

The Pyroscope server has no login of its own, so the overlay gives it no host port. Read profiles through Grafana, which has one.

## Settings

Backend settings, read by the API and the workers:

| Setting | Default | Meaning |
| --- | --- | --- |
| `PROFILING_ENABLED` | `false` | Start the profiler in each API worker and each Celery task process. |
| `PROFILING_SERVER_ADDRESS` | unset | `http` or `https` address of a Pyroscope-compatible server. A user name, password, query string or fragment in the address is refused. |
| `PROFILING_SAMPLE_RATE` | `100` | Stack samples per second in each process, from 1 to 250. |

Read by `docker compose` for the overlay:

| Variable | Default | Meaning |
| --- | --- | --- |
| `PROFILING_SAMPLE_RATE` | `100` | Passed to the three backend services. |
| `PROFILING_RETENTION` | `7d` | How long the server keeps profiles. |

Build argument of the backend image:

| Argument | Default | Meaning |
| --- | --- | --- |
| `INSTALL_PROFILING` | `0` | `1` installs the client from `backend/requirements-profiling-lock.txt`, a hashed lock with one package and no dependencies (about 5 MB). |

## Check that it is running

Each profiled process logs `profiling_started` once, with its role and sample rate. If profiling was asked for but did not start, the process logs `profiling_not_started` once with a reason:

| Reason | Cause |
| --- | --- |
| `client_not_installed` | The image was built without `INSTALL_PROFILING=1`. |
| `no_server_address` | `PROFILING_SERVER_ADDRESS` is empty. |
| `invalid_server_address` | The address is not a plain `http` or `https` address, or it contains a credential. The address itself is not logged. |
| `client_error` | The client raised while starting. The log line names the type of the error. |

A profiler that cannot reach its server does not affect requests or tasks; the samples of that interval are dropped.

## Cost and limits

- The sampler runs inside every API worker and task process. Its effect on TestLookup's latency has not been measured. Lower `PROFILING_SAMPLE_RATE` to reduce it, and compare the latency dashboard before and after you turn profiling on.
- The server is limited to one processor and 512 MB of memory and keeps its data in the `pyroscope-data` volume.
- The scheduler (beat), the MCP server and the browser are not profiled.
- The client has no builds for Windows, so profiling works in the Linux containers only.
- Authentication to a remote server is not supported. To send profiles outside the Compose network, put a proxy that adds the credential between the application and the server, and use `https`.
- The offline bundle does not contain this overlay. A bundle built with telemetry lists the Pyroscope image among its external prerequisites; you need it only if you add profiling yourself.
- Kubernetes, K3s and OpenShift manifests for the server are not included. Set the three backend settings on the API and worker deployments, build the image with the client, and run or rent the server yourself.

## What the overlay starts

One container, `pyroscope`, from an image pinned by digest in [`image-lock.json`](../../infra/monitoring/pyroscope/image-lock.json). It runs with a read-only root file system, no Linux capabilities and no host port, on two private networks: one shared with the API and the workers, which write, and one shared with Grafana, which reads. Its self-profiling and its anonymous usage statistics are switched off.

The Pyroscope server is licensed under the AGPL, version 3, like Grafana and Loki. TestLookup refers to the upstream image and does not include it in its release archives or offline bundles. The client inside the backend image is licensed under Apache-2.0.

## Checked

The backend's profiling module was run with the client (2.0.1) on Python 3.14 as a non-root user with a read-only file system and no capabilities, against the pinned server (2.5.1) started with the overlay's arguments and the same confinement. Profiles for both services arrived with only the three labels above and were read back through the pinned Grafana image with the overlay's data source. The overlay was rendered with the source and release Compose files, with and without the telemetry overlay, and passed the repository's infrastructure policy in all four.

Not checked: the overlay running under Docker Compose with the full application, and the effect on request latency.
