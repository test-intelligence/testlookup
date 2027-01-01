/**
 * A plan item's "Ran against" cell and the steps of the version it ran (W28
 * TCM-05). An execution records the case version current when it was
 * recorded (`executed_case_version`); editing the case later never changes it,
 * so the old execution keeps pointing at the steps it ran.
 *
 * The cell: "—" (not run), "not recorded" (run before versions were recorded),
 * a "v3" button, and "· case now v5" once the case moved on. The button opens
 * the steps under the row (the host renders them in an `InlineRowSection`);
 * they come from the case history (the existing SWR key, read only when
 * opened), which keeps the last 100 versions.
 *
 * TM-3 V4: the "Pinned to" cell. An item is pinned to its case's version when
 * it is added, and stays there while the case is edited: "v3", and
 * "· case now v5" with "Update to latest" once the case moved on. An item from
 * before pinning says "follows the case" and offers "Pin to v5". The v3
 * button opens the steps a tester is to run (the pinned version's), under the
 * row like the steps a result ran against.
 */
import type { ReactElement } from 'react'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { useTestCaseHistory } from '@/hooks/useTestManagement'
import type { TestCaseVersion, TestPlanItem } from '@/types/test-management'
import CaseFiles from './CaseFiles'
import { SharedStepsLabel } from './CaseSteps'
import { blocksOf } from './stepsModel'

function ranVersion(item: TestPlanItem): number | null {
  const v = item.executed_case_version
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

function hasRun(item: TestPlanItem): boolean {
  const status = (item.execution_status ?? '').trim()
  return status !== '' && status !== 'not_run'
}

export function PlanItemVersionCell({ item, open, onToggle }: { item: TestPlanItem; open: boolean; onToggle: () => void }) {
  const ran = ranVersion(item)
  if (ran === null) {
    return (
      <span className="text-xs text-[var(--color-text-muted)] whitespace-nowrap" data-plan-item-version={hasRun(item) ? 'not-recorded' : 'not-run'}>
        {hasRun(item) ? 'not recorded' : '—'}
      </span>
    )
  }
  const now = typeof item.case_version === 'number' ? item.case_version : null
  return (
    <span className="text-xs whitespace-nowrap" data-plan-item-version={String(ran)}>
      <button
        type="button"
        className="font-mono text-[var(--color-accent-ink)] hover:underline"
        aria-expanded={open}
        title={open ? `Hide the steps of v${ran}` : `Show the steps of v${ran}`}
        onClick={onToggle}
      >
        v{ran}
      </button>
      {now !== null && now !== ran && <span className="text-[var(--color-text-muted)]"> · case now v{now}</span>}
    </span>
  )
}

function pinnedVersion(item: TestPlanItem): number | null {
  const v = item.pinned_case_version
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

const FOLLOWS_THE_CASE = 'follows the case'
const FOLLOWS_THE_CASE_TITLE = 'Added before items were pinned to a case version: it runs against the case as it reads now'

interface PlanItemPinCellProps {
  item: TestPlanItem
  open: boolean
  onToggle: () => void
  /** TESTER and above: the buttons that move the pin. */
  canWrite: boolean
  busy: boolean
  /** Pin this item to its case's current version. */
  onUpdate: () => void
}

export function PlanItemPinCell({ item, open, onToggle, canWrite, busy, onUpdate }: PlanItemPinCellProps) {
  const pinned = pinnedVersion(item)
  const now = typeof item.case_version === 'number' ? item.case_version : null
  const action = 'ml-2 text-[var(--color-accent-ink)] hover:underline disabled:opacity-50 disabled:no-underline'
  if (pinned === null) {
    return (
      <span className="text-xs whitespace-nowrap" data-plan-item-pin="live">
        <span className="text-[var(--color-text-muted)]" title={FOLLOWS_THE_CASE_TITLE}>{FOLLOWS_THE_CASE}</span>
        {canWrite && now !== null && (
          <button type="button" className={action} disabled={busy} title={`Keep this item on v${now} while the case is edited`} onClick={onUpdate}>
            Pin to v{now}
          </button>
        )}
      </span>
    )
  }
  const behind = now !== null && now !== pinned
  return (
    <span className="text-xs whitespace-nowrap" data-plan-item-pin={String(pinned)}>
      <button
        type="button"
        className="font-mono text-[var(--color-accent-ink)] hover:underline"
        aria-expanded={open}
        aria-label={`Pinned to v${pinned}`}
        title={open ? `Hide the steps of v${pinned}` : `Show the steps of v${pinned}`}
        onClick={onToggle}
      >
        v{pinned}
      </button>
      {behind && <span className="text-[var(--color-text-muted)]"> · case now v{now}</span>}
      {behind && canWrite && (
        <button
          type="button"
          className={action}
          disabled={busy}
          title={`Pin this item to v${now}; the plan's history keeps v${pinned}`}
          onClick={onUpdate}
        >
          Update to latest
        </button>
      )}
    </span>
  )
}

interface PlanItemVersionStepsProps {
  item: TestPlanItem
  /** `ran` (default): the version the recorded result ran against. `pinned`: the version a tester is to run. */
  kind?: 'pinned' | 'ran'
}

export function PlanItemVersionSteps({ item, kind = 'ran' }: PlanItemVersionStepsProps) {
  const ran = kind === 'pinned' ? pinnedVersion(item) : ranVersion(item)
  const { data, error, isLoading } = useTestCaseHistory(ran === null ? undefined : item.test_case_id)
  if (ran === null) return <></>

  let body: ReactElement
  if (isLoading && !data) {
    body = <div className="flex justify-center py-3"><LoadingSpinner size="sm" /></div>
  } else if (error || !Array.isArray(data)) {
    body = <p className="m-0 text-xs text-[var(--color-text-muted)]">This case&apos;s history could not be read</p>
  } else {
    const version = (data as TestCaseVersion[]).find((v) => v.version === ran)
    if (!version) {
      body = <p className="m-0 text-xs text-[var(--color-text-muted)]">v{ran} is older than the last 100 versions</p>
    } else {
      const steps = Array.isArray(version.steps) ? version.steps : []
      body = (
        <div className="space-y-2">
          <p className="m-0 text-xs font-medium text-[var(--color-text)] [overflow-wrap:anywhere]">
            v{ran} · {version.title}
          </p>
          {steps.length === 0 ? (
            <p className="m-0 text-xs text-[var(--color-text-muted)]">No steps in v{ran}.</p>
          ) : (
            <ol className="m-0 pl-0 list-none space-y-1.5">
              {blocksOf(steps, version.shared_steps).flatMap((block) => block.steps.map((step, at) => (
                <li key={block.start + at} className="text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]" data-plan-item-step="">
                  {block.shared && at === 0 && <SharedStepsLabel use={block.shared} />}
                  <span className="font-mono text-[var(--color-text-muted)]">#{block.start + at + 1}</span>{' '}
                  <span className="whitespace-pre-wrap text-[var(--color-text)]">{step.action}</span>
                  {step.expected_result && (
                    <span className="block whitespace-pre-wrap pl-5 text-[var(--color-text-muted)]">Expected: {step.expected_result}</span>
                  )}
                </li>
              )))}
            </ol>
          )}
          {version.expected_result && (
            <p className="m-0 text-xs text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
              <span className="font-medium">Expected result:</span> {version.expected_result}
            </p>
          )}
          <CaseFiles files={version.files} labelClassName="m-0 text-xs font-medium text-[var(--color-text-secondary)]" />
        </div>
      )
    }
  }

  return (
    <div className="space-y-1" data-plan-item-steps={String(ran)} data-plan-item-steps-kind={kind}>
      <p className="m-0 eyebrow uppercase text-[var(--color-text-muted)]">
        {kind === 'pinned' ? `Steps to run (pinned v${ran})` : `Steps it ran against (v${ran})`}
      </p>
      {body}
    </div>
  )
}
