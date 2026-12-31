/**
 * Settings › System › System health (ADMIN): its three reads beside the shell's `/health/details` poll.
 *
 * One SWR key each; no key (no request) when `enabled` is false, so a non-admin who opens the URL reads the
 * "Only administrators …" sentence and never a 403 toast. A malformed answer is an `error`, never an empty
 * panel. No polling: the page has a Refresh button, and its "Checked" time is when the answer arrived.
 */
import useSWR from 'swr'
import { getIngestionHealth, getLogLevels, getSystemSignals } from '@/services/systemHealthService'
import {
  parseIngestionHealth, parseLogLevels, parseSystemSignals,
  type IngestionHealth, type LogLevels, type SystemSignals,
} from '@/types/systemSignals'

export const SYSTEM_SIGNALS_KEY = ['system-health', 'signals'] as const
export const LOG_LEVELS_KEY = ['system-health', 'log-levels'] as const
export const INGESTION_HEALTH_KEY = ['system-health', 'ingestion'] as const

export const MALFORMED_ANSWER = 'The server answered, but the answer could not be read.'

/** The request succeeded and its body was not the expected shape: not an outage, so not worded as one. */
export class MalformedAnswer extends Error {
  constructor() {
    super(MALFORMED_ANSWER)
    this.name = 'MalformedAnswer'
  }
}

function reader<T>(get: () => Promise<unknown>, parse: (raw: unknown) => T | null): () => Promise<T> {
  return async () => {
    const parsed = parse(await get())
    if (parsed === null) throw new MalformedAnswer()
    return parsed
  }
}

export interface Read<T> {
  data: T | null
  error: unknown
  isLoading: boolean
  refresh: () => Promise<unknown>
}

const OPTIONS = { revalidateOnFocus: false, shouldRetryOnError: false } as const

function useRead<T>(key: readonly string[] | null, fetcher: () => Promise<T>): Read<T> {
  const { data, error, isLoading, mutate } = useSWR<T>(key, fetcher, OPTIONS)
  return { data: data ?? null, error, isLoading, refresh: () => mutate() }
}

const readSignals = reader(getSystemSignals, parseSystemSignals)
const readLogLevels = reader(getLogLevels, parseLogLevels)
const readIngestion = reader(getIngestionHealth, parseIngestionHealth)

export const useSystemSignals = (enabled = true): Read<SystemSignals> => useRead(enabled ? SYSTEM_SIGNALS_KEY : null, readSignals)
export const useLogLevels = (enabled = true): Read<LogLevels> => useRead(enabled ? LOG_LEVELS_KEY : null, readLogLevels)
export const useIngestionHealth = (enabled = true): Read<IngestionHealth> => useRead(enabled ? INGESTION_HEALTH_KEY : null, readIngestion)
