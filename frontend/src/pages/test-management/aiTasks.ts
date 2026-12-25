/**
 * The model's work for Test management (AI Generate, AI Create Plan, Generate
 * Strategy) runs in the background: the request is answered at once with a
 * task id, and how it ended is read from the task status route. A task that is
 * not followed fails without a word to the person who started it.
 */
import { useCallback, useEffect, useRef } from 'react'
import { testManagementService } from '@/services/testManagementService'

/**
 * D-58: how often, and for how long, a task is followed. The worst case is two 300 s attempts and the 30 s retry
 * wait, plus the wait behind pipelines on the shared queue, so the follow lasts 15 min. A few failed status reads
 * in a row are tolerated before the follow gives up.
 */
const POLL_MS = 3000
const POLL_LIMIT_MS = 15 * 60 * 1000
const STATUS_TRIES = 3

export type AiTaskEnd =
  | { status: 'success'; result?: { saved?: number } | null }
  /** `error`: the task's own sentence. The server passes on nothing else, so there may be none. */
  | { status: 'failure'; error?: string | null }
  /** Several status reads in a row failed. */
  | { status: 'unread' }
  /** Still going when the follow ended (its limit, or nobody is there any more): not a failure. */
  | { status: 'running' }

/** Resolves after `ms`, or at once when `signal` aborts. */
const pause = (ms: number, signal: AbortSignal) =>
  new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener('abort', () => { clearTimeout(timer); resolve() }, { once: true })
  })

/** Reads the task's status until it has ended, `signal` aborts or the limit is over. */
export async function followAiTask(taskId: string, signal: AbortSignal): Promise<AiTaskEnd> {
  const deadline = Date.now() + POLL_LIMIT_MS
  let failedReads = 0
  while (Date.now() < deadline) {
    await pause(POLL_MS, signal)
    if (signal.aborted) break
    try {
      const { status, result, error } = await testManagementService.aiTaskStatus<{ saved?: number }>(taskId)
      if (signal.aborted) break
      if (status === 'success') return { status, result }
      if (status === 'failure') return { status, error }
      failedReads = 0
    } catch {
      if (signal.aborted) break
      failedReads += 1
      if (failedReads >= STATUS_TRIES) return { status: 'unread' }
    }
  }
  return { status: 'running' }
}

export type FollowAiTask = (taskId: string, onEnd: (end: AiTaskEnd) => void) => void

/**
 * Follows any number of tasks for a page: `onEnd` hears how each one ended, unless the page is gone or shows
 * another project by then (no status reads, messages or list reloads for a page that is gone).
 */
export function useAiTasks(projectId: string | null): FollowAiTask {
  const page = useRef<AbortController | null>(null)
  useEffect(() => {
    const shown = new AbortController()
    page.current = shown
    return () => shown.abort()
  }, [projectId])
  return useCallback((taskId, onEnd) => {
    const signal = page.current?.signal
    if (!signal) return
    void followAiTask(taskId, signal).then((end) => { if (!signal.aborted) onEnd(end) })
  }, [])
}
