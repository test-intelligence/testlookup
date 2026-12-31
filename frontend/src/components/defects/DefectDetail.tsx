/**
 * A defect's detail (issue 994), opened under its row on the Defects page by
 * the row's title: the failed test it is linked to, the run, the cluster it
 * was promoted from, and **Open in Failures**, which lands on the Failures
 * page with that failure's group open (`defectEvidence.ts`). Read only: the
 * row's "Defect actions" menu changes a defect.
 *
 * Every value comes from the list row (`GET /analytics/defects`), so opening
 * the detail asks the server nothing. A part the defect does not have says so
 * in words; it is never a dead link.
 */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { InlineFormSection } from '@/components/ui/inPage/InlineFormSection'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import type { DefectItem } from '@/types/analytics'
import { formatNumber, runBuildLabel } from '@/utils/formatters'
import { failureGroupHref, hasEvidenceKeys, runAnalysisHref, runHref, testResultHref } from './defectEvidence'

const LINK = 'text-[var(--color-accent-ink)] hover:underline'
const NONE = 'text-[var(--color-text-muted)]'

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5" data-defect-fact={label}>
      <dt className="eyebrow uppercase text-[var(--color-text-muted)]">{label}</dt>
      <dd className="m-0 min-w-0 text-sm text-[var(--color-text)]">{children}</dd>
    </div>
  )
}

export interface DefectDetailProps {
  defect: DefectItem
  /** The row's title, as the table shows it. */
  title: string
  onClose: () => void
  /** The table's slot: the detail is one of the things a row can have open. */
  slot?: InlineSlot
}

export default function DefectDetail({ defect, title, onClose, slot }: DefectDetailProps) {
  const testHref = testResultHref(defect.run_id, defect.test_case_id)
  const run = runHref(defect.run_id)
  const analysis = runAnalysisHref(defect.run_id)
  const failures = failureGroupHref(defect.error_signature)
  const known = hasEvidenceKeys(defect)
  const size = defect.cluster_size
  return (
    <InlineFormSection
      title="Defect details"
      description={<span className="block truncate text-xs text-[var(--color-text-muted)]" title={title}>{title}</span>}
      onClose={onClose}
      slot={slot}
      autoFocus={false}
      testId="defect-detail"
    >
      {!known ? (
        <p className={`m-0 text-sm ${NONE}`}>This server does not say which test, run or cluster this defect came from.</p>
      ) : (
        <>
          <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-3">
            <Fact label="Linked test">
              {defect.test_name ? (
                <>
                  <span className="block truncate" title={defect.test_name}>{defect.test_name}</span>
                  {defect.suite_name && <span className={`block truncate text-xs ${NONE}`}>{defect.suite_name}</span>}
                  {testHref
                    ? <Link to={testHref} className={`text-xs ${LINK}`}>Open test result</Link>
                    : <span className={`text-xs ${NONE}`}>Its result is no longer stored.</span>}
                </>
              ) : (
                <span className={NONE}>No failed test is linked to this defect.</span>
              )}
            </Fact>
            <Fact label="Run">
              {run ? (
                <>
                  <span className="block truncate font-mono text-xs" title={defect.run_id ?? undefined}>
                    {runBuildLabel({ id: defect.run_id, build_number: defect.run_build_number })}
                  </span>
                  <Link to={run} className={`text-xs ${LINK}`}>Open run</Link>
                </>
              ) : (
                <span className={NONE}>No run is recorded for this defect.</span>
              )}
            </Fact>
            <Fact label="Cluster">
              {defect.cluster_id ? (
                <>
                  <span className="block truncate" title={defect.cluster_label ?? undefined}>
                    {defect.cluster_label ?? 'Failure cluster'}
                  </span>
                  <span className={`block text-xs ${NONE}`}>
                    <span className="font-mono">{defect.cluster_id}</span>
                    {size != null && <> · {formatNumber(size)} {size === 1 ? 'test' : 'tests'}</>}
                  </span>
                  {analysis && <Link to={analysis} className={`text-xs ${LINK}`}>Open the run&apos;s analysis</Link>}
                </>
              ) : (
                <span className={NONE}>Not promoted from a failure cluster.</span>
              )}
            </Fact>
          </dl>
          <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1">
            {failures ? (
              <>
                <Link to={failures} className="btn-secondary btn-sm inline-flex items-center gap-1.5" data-open-in-failures="">
                  Open in Failures <ArrowRight className="h-3 w-3" aria-hidden />
                </Link>
                <span className={`text-xs ${NONE}`}>
                  The failures with the same error, in the window and release selected on that page.
                </span>
              </>
            ) : (
              <span className={`text-xs ${NONE}`} data-open-in-failures="none">
                {defect.test_case_id
                  ? 'The linked failure has no error message, so there is no failure group to open in Failures.'
                  : 'No failed test is linked, so there is no failure group to open in Failures.'}
              </span>
            )}
          </div>
        </>
      )}
    </InlineFormSection>
  )
}
