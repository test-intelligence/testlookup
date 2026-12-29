import useSWR from 'swr'
import { listAssistantClients, listEveryonesAssistants } from '@/services/oauthService'
import { appMutate } from '@/utils/swrCacheMutate'

/**
 * What an administrator sees of the assistants (ChatGPT, Claude, …): everybody's connections, and the assistants that
 * may connect. Both calls answer 403 to anyone else and 404 while signing in from an assistant is off, so neither is
 * retried by itself.
 */
const KEY = 'assistant-admin'
const OPTIONS = { revalidateOnFocus: false, shouldRetryOnError: false } as const

export const CONNECTIONS_PAGE_SIZE = 25

export function useEveryonesAssistants(q: string, page: number) {
  return useSWR(
    [KEY, 'connections', q, page] as const,
    () => listEveryonesAssistants({ ...(q ? { q } : {}), page, page_size: CONNECTIONS_PAGE_SIZE }),
    { ...OPTIONS, keepPreviousData: true },
  )
}

export function useAssistantClients() {
  return useSWR([KEY, 'clients'] as const, listAssistantClients, OPTIONS)
}

/** Both lists: ending a connection changes an assistant's count, and disabling an assistant ends its connections. */
export function refreshAssistantAdmin() {
  return appMutate((key: unknown) => Array.isArray(key) && key[0] === KEY)
}
