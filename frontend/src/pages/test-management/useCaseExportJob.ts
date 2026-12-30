/**
 * TM-2 E4 — one background export of the Cases page or the Audit tab: start
 * it, read it until it settles, download the file.
 *
 * - `kinds` are the exports the caller shows; another kind found in progress is
 *   named by the server's refusal and otherwise left alone.
 * - `start` answers the direct export's `export_too_large`. A 409
 *   `export_running` adopts the export already in progress instead of failing.
 * - While the export is queued or running it is read every two seconds. An
 *   export started here downloads by itself when it finishes; one found on
 *   return (`resume`) waits for its Download button.
 * - A 404 while reading (the account left the project) drops the export.
 *
 * The Cases page calls `resume` when its menu opens, not on mount: a page
 * that never opens Export asks for nothing.
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import toast from 'react-hot-toast'
import {
  caseExportJobService,
  type CaseExportJob,
  type CaseExportKind,
} from '@/services/caseExportJobService'
import {
  BACKGROUND_DOWNLOAD_FAILED,
  BACKGROUND_FAILED,
  BACKGROUND_START_FAILED,
  BACKGROUND_STARTED,
  CASE_EXPORT_POLL_MS,
  caseExportFilters,
  currentExport,
  exportRefusal,
  isLive,
  readyToast,
} from './caseExportJobModel'

function refusalOf(error: unknown) {
  const response = (error as { response?: { status?: number; data?: { detail?: unknown } } } | null | undefined)?.response
  return { status: response?.status ?? null, ...exportRefusal(response?.data?.detail) }
}

export interface CaseExportJobState {
  job: CaseExportJob | null
  /** True while a start or a download request is in flight. */
  working: boolean
  start: (kind: CaseExportKind, format: string, params?: Record<string, unknown>, startedText?: string) => Promise<void>
  download: () => Promise<void>
  resume: () => void
}

export const CASE_KINDS: readonly CaseExportKind[] = ['cases', 'history']

export function useCaseExportJob(projectId: string | null, kinds: readonly CaseExportKind[] = CASE_KINDS): CaseExportJobState {
  // Held with its project: another project's export is not this one's.
  const [held, setHeld] = useState<{ projectId: string; job: CaseExportJob | null } | null>(null)
  const job = held !== null && held.projectId === projectId ? held.job : null
  const setJob = useCallback((next: CaseExportJob | null | ((current: CaseExportJob | null) => CaseExportJob | null)) => {
    if (!projectId) return
    setHeld((was) => {
      const current = was !== null && was.projectId === projectId ? was.job : null
      return { projectId, job: typeof next === 'function' ? next(current) : next }
    })
  }, [projectId])
  const [working, setWorking] = useState(false)
  /** The export started from this page: it downloads by itself when it finishes. */
  const startedHere = useRef<string | null>(null)
  const resumedFor = useRef<string | null>(null)

  const fetchFile = useCallback(async (jobId: string): Promise<boolean> => {
    try {
      await caseExportJobService.download(jobId)
      return true
    } catch (error) {
      const refusal = refusalOf(error)
      toast.error(refusal.message ?? (error instanceof Error && !refusal.status ? error.message : BACKGROUND_DOWNLOAD_FAILED))
      return false
    }
  }, [])

  const live = isLive(job)
  const jobId = job?.id ?? null
  useEffect(() => {
    if (!jobId || !live) return undefined
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const read = async () => {
      let next: CaseExportJob
      try {
        next = await caseExportJobService.get(jobId)
      } catch (error) {
        if (cancelled) return
        if (refusalOf(error).status === 404) setJob(null)
        else timer = setTimeout(() => void read(), CASE_EXPORT_POLL_MS)
        return
      }
      if (cancelled) return
      setJob(next)
      if (isLive(next)) {
        timer = setTimeout(() => void read(), CASE_EXPORT_POLL_MS)
        return
      }
      if (startedHere.current !== next.id) return
      startedHere.current = null
      if (next.status === 'failed') toast.error(next.error?.trim() || BACKGROUND_FAILED)
      else if (next.status === 'succeeded' && (await fetchFile(next.id))) toast.success(readyToast(next))
    }
    timer = setTimeout(() => void read(), CASE_EXPORT_POLL_MS)
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [jobId, live, fetchFile, setJob])

  const start = useCallback<CaseExportJobState['start']>(async (kind, format, params, startedText = BACKGROUND_STARTED) => {
    if (!projectId) return
    setWorking(true)
    try {
      // The audit trail's filters are sent as they are; the case list's params hold more than filters.
      const created = await caseExportJobService.start(projectId, kind, format, kind === 'audit' ? { ...params } : caseExportFilters(params))
      startedHere.current = created.id
      setJob(created)
      toast(startedText)
    } catch (error) {
      const refusal = refusalOf(error)
      if (refusal.code === 'export_running' && refusal.jobId) {
        // The export already in progress is the one to wait for.
        try {
          const running = await caseExportJobService.get(refusal.jobId)
          if (kinds.includes(running.kind)) {
            startedHere.current = running.id
            setJob(running)
          }
        } catch {
          /* the sentence below still says what happened */
        }
      }
      toast.error(refusal.message ?? BACKGROUND_START_FAILED)
    } finally {
      setWorking(false)
    }
  }, [projectId, setJob, kinds])

  const download = useCallback(async () => {
    if (!jobId) return
    setWorking(true)
    try {
      if (!(await fetchFile(jobId))) {
        // It may have expired since it was read: show what it is now.
        try {
          setJob(await caseExportJobService.get(jobId))
        } catch {
          setJob(null)
        }
      }
    } finally {
      setWorking(false)
    }
  }, [jobId, fetchFile, setJob])

  const resume = useCallback(() => {
    if (!projectId || resumedFor.current === projectId) return
    resumedFor.current = projectId
    caseExportJobService.list(projectId).then(
      (jobs) => {
        // The project may have changed while the list was read.
        if (resumedFor.current === projectId) setJob((current) => current ?? currentExport(jobs.filter((job) => kinds.includes(job.kind))))
      },
      () => {
        if (resumedFor.current === projectId) resumedFor.current = null
      },
    )
  }, [projectId, setJob, kinds])

  return { job, working, start, download, resume }
}
