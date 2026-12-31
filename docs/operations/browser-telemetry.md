# Browser errors and web vitals

The web app reports two things about itself to the API: JavaScript errors, and web vitals (how fast pages load and respond for the people using them). This page says what is collected, where to look at it, and what the numbers can and cannot tell you.

## What the browser sends

The browser posts small batches to `POST /api/v1/observability/frontend`. The route needs no sign-in, because errors on the sign-in page matter too.

| Record | When | Fields kept |
|---|---|---|
| Error | An uncaught exception (`error`), a promise nobody handled (`unhandledrejection`), or a page replaced by its error screen (`boundary`) | Kind, message, stack, page address without query string or fragment, browser |
| Web vital | Once per page view for each of LCP, INP, FCP, TTFB and CLS | Name, value, the browser's own rating (`good`, `needs-improvement`, `poor`), page address without query string or fragment |

Each record becomes one log line (event `frontend_error` or `web_vital`, logger `observability.frontend`) and is counted in Prometheus.

## Metrics

| Metric | Labels | Meaning |
|---|---|---|
| `testlookup_frontend_errors_total` | `kind` | Errors reported, by kind |
| `testlookup_frontend_web_vitals_total` | `vital`, `rating` | Measurements reported, by vital and rating |
| `testlookup_frontend_web_vital_seconds` | `vital` | Histogram of LCP, INP, FCP and TTFB in seconds |
| `testlookup_frontend_layout_shift_score` | none | Histogram of CLS scores (a score, not a time) |

Label values come from fixed sets. A kind, vital or rating the server does not know is counted as `other`. No label holds a page address, a message or a user, so a caller cannot create a series. The page is in the log line.

A value is recorded in a histogram only when it is a finite number of zero or more, for a vital with a known unit. Other measurements are counted and not recorded.

## Dashboard

**TestLookup — Browser errors and web vitals** (`infra/monitoring/grafana/dashboards/testlookup-frontend.json`). The monitoring Compose file mounts the whole dashboards folder, so it appears after a Grafana restart. With another Grafana, import the JSON file.

- **Browser errors:** errors and page crashes in the selected range, errors by kind over time, and posts to the route by answer.
- **Web vitals:** the 75th percentile of each vital over the last hour, with a line at the published good and poor limits; the share of measurements rated good; poor measurements by vital; and how many measurements arrived.

| Vital | Good at most | Poor above |
|---|---|---|
| LCP (largest contentful paint) | 2.5 s | 4 s |
| INP (interaction to next paint) | 0.2 s | 0.5 s |
| FCP (first contentful paint) | 1.8 s | 3 s |
| TTFB (time to first byte) | 0.8 s | 1.8 s |
| CLS (cumulative layout shift) | 0.1 | 0.25 |

To find the page and message behind a rise, search the logs for `frontend_error`, or for `web_vital` with `rating` `poor`.

## Limits

- **Anyone can post to the route.** The numbers are what was reported, not a verified count. No alert rule reads these metrics, and a test keeps it that way.
- **Rate-limited posts are not counted.** The per-address limit (60 a minute in production) answers before requests are counted, so a 429 appears in neither the dashboard nor these metrics.
- **A percentile needs measurements.** With a few page views an hour, the 75th percentile moves with each one. The "Measurements received" panel shows how many there were.
- **A browser that blocks the post reports nothing.** Content blockers and closed tabs lose records; treat a count as a lower bound.

Tests: `backend/tests/regression/test_browser_telemetry_metrics.py`, `backend/tests/regression/test_browser_telemetry_route_is_bounded.py`.
