import { getData } from './http'

/**
 * Settings › System › System health. Three reads, each RAW (parsed in `types/systemSignals`), each with
 * `suppressToast: true`: the page shows a failed read in the panel it belongs to, with a Retry.
 *
 * Every request path is written out in full in its call (the SPA wire-contract guard reads them).
 */

/** ADMIN: tool addresses and active alerts. */
export function getSystemSignals(): Promise<unknown> {
  return getData<unknown>('/api/v1/admin/system-health/signals', { suppressToast: true })
}

/** ADMIN: the start-up log level and the temporary overrides. */
export function getLogLevels(): Promise<unknown> {
  return getData<unknown>('/api/v1/admin/log-levels', { suppressToast: true })
}

/** Any signed-in user: the ingestion gate, queues and dead letters. At the platform root, like `/health/details`. */
export function getIngestionHealth(): Promise<unknown> {
  return getData<unknown>('/health/ingestion', { suppressToast: true })
}
