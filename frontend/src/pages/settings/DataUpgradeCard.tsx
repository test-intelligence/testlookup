/**
 * DataUpgradeCard — "Data from earlier versions" on /settings/storage (TM-9). ADMIN only: StoragePage renders it for
 * an administrator, so nobody else requests the list.
 *
 * One row per kind of data that moved after 0.1.1: what is left to bring in, what the newest backfill wrote, and what
 * the newest comparison of old and new found. "Bring in" queues that kind's backfill; "Compare now" queues the
 * comparison that otherwise runs every night. Both answer at once: the list is re-read until the worker's part shows,
 * for at most two minutes, and then the card says that it has not started. A refusal is the server's sentence, in the
 * card. Names of plans, strategies and test cases are customer data: React text only.
 */
import { useEffect, useState } from 'react'
import toast from 'react-hot-toast'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useDataUpgrades } from '@/hooks/useDataUpgrades'
import { dataUpgradeService } from '@/services/dataUpgradeService'
import type { DataUpgrade, DataUpgradeName } from '@/types/dataUpgrade'
import {
  checkLine,
  copyLine,
  differenceLines,
  driftOf,
  KIND_WORDS,
  marksOf,
  refusalSentence,
  statusLine,
  stillWaiting,
  unlistedLine,
  UPGRADE_TEXT,
  type Marks,
  type Queued,
  type Tone,
} from './dataUpgradeModel'

/** How long the card waits for the worker before it says so. */
const AWAIT_MS = 120_000

const INK: Record<Tone, string> = {
  plain: 'text-[var(--color-text)]',
  muted: 'text-[var(--color-text-muted)]',
  good: 'text-[var(--ui-success-ink)]',
  warning: 'text-[var(--ui-warning-ink)]',
  bad: 'text-[var(--ui-danger-ink)]',
}
const BUTTON = 'btn-secondary flex-shrink-0 disabled:cursor-not-allowed disabled:opacity-50'

export default function DataUpgradeCard() {
  const [awaiting, setAwaiting] = useState<{ queued: Queued; from: Marks } | null>(null)
  const [sending, setSending] = useState<Queued | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [open, setOpen] = useState<DataUpgradeName | null>(null)

  const { data: kinds, error, mutate } = useDataUpgrades(
    (list) => awaiting !== null && stillWaiting(list, awaiting.queued, awaiting.from),
  )
  const pending = awaiting !== null && stillWaiting(kinds, awaiting.queued, awaiting.from) ? awaiting.queued : null

  useEffect(() => {
    if (pending === null) return undefined
    const timer = setTimeout(() => {
      setAwaiting(null)
      setProblem(UPGRADE_TEXT.notStarted)
    }, AWAIT_MS)
    return () => clearTimeout(timer)
  }, [pending])

  async function start(queued: Queued) {
    setSending(queued)
    setProblem(null)
    const from = marksOf(kinds, queued)
    try {
      await (queued === 'compare' ? dataUpgradeService.compare() : dataUpgradeService.bringIn(queued))
      toast.success(queued === 'compare' ? UPGRADE_TEXT.compareQueued : UPGRADE_TEXT.queued)
      setAwaiting({ queued, from })
    } catch (err: unknown) {
      setProblem(refusalSentence(err))
    } finally {
      setSending(null)
      void mutate()
    }
  }

  const busy = sending ?? pending
  return (
    <section className="card flex flex-col gap-3" data-upgrade-data="" aria-labelledby="data-upgrade-heading">
      <div className="flex items-center justify-between gap-4">
        <h3 id="data-upgrade-heading" className="m-0 text-sm font-semibold text-[var(--color-text)]">
          {UPGRADE_TEXT.heading}
        </h3>
        <button type="button" className={BUTTON} onClick={() => start('compare')} disabled={!kinds || busy !== null}>
          {busy === 'compare' ? UPGRADE_TEXT.comparing : UPGRADE_TEXT.compareNow}
        </button>
      </div>
      <p className="m-0 text-xs text-[var(--color-text-muted)]">{UPGRADE_TEXT.explainer}</p>
      {problem && <p className="m-0 break-words text-xs text-[var(--ui-danger-ink)]" data-upgrade-problem="">{problem}</p>}

      {error && !kinds ? (
        <p className="m-0 text-sm text-[var(--ui-danger-ink)]">{UPGRADE_TEXT.loadError}</p>
      ) : !kinds ? (
        <LoadingSpinner size="sm" />
      ) : (
        <ul className="m-0 flex list-none flex-col divide-y divide-[var(--color-border)] p-0">
          {kinds.map((kind) => (
            <KindRow
              key={kind.name}
              kind={kind}
              working={busy === kind.name || kind.running}
              blocked={busy !== null}
              open={open === kind.name}
              onStart={() => start(kind.name)}
              onToggle={() => setOpen(open === kind.name ? null : kind.name)}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

interface KindRowProps {
  kind: DataUpgrade
  working: boolean
  blocked: boolean
  open: boolean
  onStart: () => void
  onToggle: () => void
}

function KindRow({ kind, working, blocked, open, onStart, onToggle }: KindRowProps) {
  const words = KIND_WORDS[kind.name]
  const status = statusLine(kind)
  const copied = copyLine(kind)
  const check = checkLine(kind)
  const more = unlistedLine(kind)
  return (
    <li className="flex items-start justify-between gap-4 py-3 first:pt-0 last:pb-0" data-upgrade-kind={kind.name}>
      <div className="flex min-w-0 flex-1 flex-col gap-1 text-xs">
        <p className="m-0 text-sm text-[var(--color-text)]">
          <span className="font-semibold">{words.title}.</span> {words.about}
        </p>
        <p className={`m-0 break-words ${INK[status.tone]}`}>{status.text}</p>
        {copied && <p className="m-0 text-[var(--color-text-muted)]">{copied}</p>}
        <p className={`m-0 ${INK[check.tone]}`}>
          {check.text}{' '}
          {driftOf(kind) > 0 && (
            <button type="button" className="btn-ghost btn-sm" aria-expanded={open} onClick={onToggle}>
              {open ? UPGRADE_TEXT.hideDifferences : UPGRADE_TEXT.showDifferences}
            </button>
          )}
        </p>
        {open && driftOf(kind) > 0 && (
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[var(--color-text)]" data-upgrade-differences="">
            {differenceLines(kind).map((line, index) => (
              <li key={`${index}-${line}`} className="break-words">{line}</li>
            ))}
            {more && <li className="text-[var(--color-text-muted)]">{more}</li>}
          </ul>
        )}
      </div>
      {(working || kind.waiting > 0) && (
        <button type="button" className={BUTTON} onClick={onStart} disabled={working || blocked} aria-label={`${UPGRADE_TEXT.bringIn}: ${words.title}`}>
          {working ? UPGRADE_TEXT.working : UPGRADE_TEXT.bringIn}
        </button>
      )}
    </li>
  )
}
