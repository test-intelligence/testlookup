# Keep failed and slow traces, sample the rest

By default the reference collector stores every trace it accepts. On a busy installation most of those traces are ordinary successful requests, and they fill the 72-hour trace store. The optional tail-sampling overlay judges each trace after it has finished and keeps:

| Kept | Rule |
| --- | --- |
| Every failed trace | Any span has the status `ERROR`. |
| Every server error | Any span has `http.response.status_code` from 500 to 599. |
| Every slow trace | The trace lasted at least `TESTLOOKUP_TRACE_SLOW_MS` (2000 ms). |
| A share of everything else | `TESTLOOKUP_TRACE_BASELINE_PERCENT` percent (10). |

A kept trace is stored whole. Logs and metrics are not sampled.

This is for the Compose [durable telemetry profile](durable-telemetry.md) with its single collector. Kubernetes, K3s and OpenShift installations send to a site-owned gateway; apply the same policy there. Tail sampling needs every span of a trace to reach the same collector process, so a load-balanced set of collectors needs trace-ID routing in front of it.

## Turn it on

Add the overlay after the monitoring and telemetry files:

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml \
  -f docker-compose.telemetry.yml -f docker-compose.trace-sampling.yml up -d
```

The overlay starts the collector with a second configuration file, [`tail-sampling.yml`](../../infra/monitoring/otel-collector/tail-sampling.yml), which adds one processor at the end of the traces pipeline. Sampling runs after the identity filter and the privacy projection, so only already-reduced spans wait in memory. Remove the overlay file from the command to store every trace again.

## Settings

Set these in the environment that runs `docker compose`.

| Setting | Default | Meaning |
| --- | --- | --- |
| `TESTLOOKUP_TRACE_BASELINE_PERCENT` | `10` | Share of ordinary traces to keep, 0 to 100. `100` keeps everything; `0` keeps only failed, server-error and slow traces. |
| `TESTLOOKUP_TRACE_SLOW_MS` | `2000` | A trace at least this long is always kept. |
| `TESTLOOKUP_TRACE_DECISION_WAIT` | `30s` | How long the collector waits after a trace's first span before judging it. |

The collector refuses to start on a value it cannot read, for example a percentage that is not a number.

## Limits

- **Traces appear later.** A trace reaches Jaeger only after the decision wait, so allow 30 seconds before looking one up.
- **A late failure can be lost.** A span that arrives after its trace was judged follows that decision. If a request finished cleanly and a task it started fails after the decision wait, the failing span is kept only when the trace was already kept. The failure is still in the task's log record and metrics. Raise `TESTLOOKUP_TRACE_DECISION_WAIT` to cover the longest such task you need traced.
- **Waiting traces use memory.** The collector holds at most 10,000 traces while they wait. Above that it judges the oldest early, which can split a trace. The existing 384 MiB memory limiter still applies.
- **Waiting traces are not on disk.** A collector restart loses the traces still waiting for a decision. Kept traces are queued on disk as before.
- **Application sampling still comes first.** `OTEL_TRACES_SAMPLER` on the API and `TESTLOOKUP_TELEMETRY_TRACE_SAMPLE_RATIO` on the MCP service decide what is sent at all. Leave them at their defaults so the collector sees every failure.
- **The release signal gate needs its traces.** The [release signal gate](release-signal-gate.md) looks up specific traces. Run it without this overlay, or with `TESTLOOKUP_TRACE_BASELINE_PERCENT=100`.

## Check that it works

Prometheus already scrapes the collector's own metrics (job `testlookup-otel-collector`).

| Question | Query |
| --- | --- |
| How many traces are kept and dropped? | `sum by (sampled) (rate(otelcol_processor_tail_sampling_global_count_traces_sampled[5m]))` |
| Which rule keeps them? | `sum by (policy) (rate(otelcol_processor_tail_sampling_count_traces_sampled{sampled="true"}[5m]))` |
| How many traces are waiting? | `otelcol_processor_tail_sampling_sampling_traces_on_memory` |
| Were traces judged early for lack of room? | `increase(otelcol_processor_tail_sampling_sampling_trace_dropped_too_early[1h])` |

If the last query is above zero, lower the decision wait or the trace volume.

The overlay is validated against the same pinned Collector Contrib release as the base configuration. `scripts/monitoring/tests/test_trace_tail_sampling.py` runs that release, sends failed, slow, server-error and ordinary traces, and checks which ones come out.
