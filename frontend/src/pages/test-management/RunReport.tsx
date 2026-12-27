/**
 * The report of a test plan run (TM-5 X8), in place of its list of test cases:
 * the burndown, the results by suite, by person and by environment, and every
 * failed or blocked test case. Export is the run's results as a file. Every
 * member reads it, of an open run and of a closed one.
 */
import { useMemo, type ReactNode } from 'react'
import BurndownChartFrame from '@/components/charts/BurndownChart'
import { buildBurndownModel } from '@/components/charts/burndownModel'
import { readyState } from '@/components/charts/chartStateCore'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { Panel } from '@/components/ui/PanelHeader'
import { Table, Td, Th } from '@/components/ui/Table'
import { usePlanRunReport } from '@/hooks/useTestManagement'
import type { TestPlanRunCounts, TestPlanRunReport } from '@/types/test-management'
import { formatNumber } from '@/utils/formatters'
import DataExportMenu from './DataExportMenu'
import {
  RUN_RESULTS_LABEL, RUN_RESULTS_MENU_LABEL, RUN_RESULTS_NOTE, PLAN_RESULTS_FAILED, runResultsExportOptions,
} from './dataExportModel'
import { fmtDateTime } from './format'
import {
  BURNDOWN_TITLE, ITEM_STATUS_LABELS, NO_PROBLEMS, NO_SUITE, RESULT_STATUSES, burndownText, personName, shownOf, unassignedText,
} from './planRunsModel'
import { RunCountsBar, RunStateChip, RunStatusChip } from './runUi'

const MUTED = 'text-[var(--color-text-secondary)]'

/** One row of counts: the bar, a number per result, what is not run, and all of them. */
function CountCells({ counts }: { counts: TestPlanRunCounts }) {
  return (
    <>
      <Td className="min-w-32"><RunCountsBar counts={counts} /></Td>
      {RESULT_STATUSES.map((status) => <Td key={status} numeric className={MUTED}>{formatNumber(counts[status])}</Td>)}
      <Td numeric className={MUTED}>{formatNumber(counts.not_run)}</Td>
      <Td numeric>{formatNumber(counts.total)}</Td>
    </>
  )
}

function CountHeads() {
  return (
    <>
      <Th>Progress</Th>
      {RESULT_STATUSES.map((status) => <Th key={status} numeric>{ITEM_STATUS_LABELS[status]}</Th>)}
      <Th numeric>{ITEM_STATUS_LABELS.not_run}</Th>
      <Th numeric>All</Th>
    </>
  )
}

function Section({ title, subtitle, name, children }: { title: string; subtitle?: string | null; name: string; children: ReactNode }) {
  return (
    <div data-run-report-section={name}>
      <Panel title={title} subtitle={subtitle ?? undefined}><div className="overflow-x-auto">{children}</div></Panel>
    </div>
  )
}

function Suites({ report }: { report: TestPlanRunReport }) {
  return (
    <Section name="suites" title="By suite" subtitle={shownOf(report.suites.length, report.suites_total, 'suite')}>
      <Table density="dense">
        <thead><tr><Th>Suite</Th><CountHeads /></tr></thead>
        <tbody>
          {report.suites.map((suite) => (
            <tr key={suite.suite_name ?? ''} className="table-row">
              <Td className="max-w-xs [overflow-wrap:anywhere]">{suite.suite_name ?? NO_SUITE}</Td><CountCells counts={suite.counts} />
            </tr>
          ))}
        </tbody>
      </Table>
    </Section>
  )
}

function People({ report, onOpenPerson }: { report: TestPlanRunReport; onOpenPerson: (person: { id: string; name: string }) => void }) {
  const unassigned = unassignedText(report.unassigned_to_do)
  return (
    <Section name="people" title="By tester" subtitle={report.people.length > 0 ? unassigned : null}>
      {report.people.length === 0 ? (
        <p className="m-0 px-4 py-6 text-sm text-[var(--color-text-muted)]">Nobody has recorded a result, and nobody is assigned to a test case.</p>
      ) : (
        <Table density="dense">
          <thead>
            <tr>
              <Th>Tester</Th><Th numeric>Assigned</Th><Th numeric>Still to run</Th><Th numeric>Recorded</Th>
              {RESULT_STATUSES.map((status) => <Th key={status} numeric>{ITEM_STATUS_LABELS[status]}</Th>)}
            </tr>
          </thead>
          <tbody>
            {report.people.map((person) => (
              <tr key={person.user_id ?? 'deleted'} className="table-row">
                <Td className="[overflow-wrap:anywhere]">
                  {person.user_id && person.assigned > 0 ? (
                    <button
                      type="button" className="text-left text-[var(--color-text)] hover:underline" title="Show the test cases assigned to this person"
                      onClick={() => onOpenPerson({ id: person.user_id as string, name: personName(person) })}
                    >
                      {personName(person)}
                    </button>
                  ) : personName(person)}
                </Td>
                {[person.assigned, person.to_do, person.recorded, ...RESULT_STATUSES.map((status) => person[status])].map((value, index) => (
                  <Td key={index} numeric className={MUTED}>{formatNumber(value)}</Td>
                ))}
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Section>
  )
}

function Environments({ report, onOpenRun }: { report: TestPlanRunReport; onOpenRun: (runId: string) => void }) {
  const rows = report.environments
  // One run without an environment says nothing the page does not say already.
  if (rows.length < 2 && !rows[0]?.environment_name) return null
  return (
    <Section name="environments" title="By environment" subtitle={rows.length > 1 ? 'These runs were started together, one for each environment.' : null}>
      <Table density="dense">
        <thead><tr><Th>Environment</Th><Th>Run</Th><CountHeads /></tr></thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.run_id} className="table-row" data-run-report-environment={row.run_id}>
              <Td className="[overflow-wrap:anywhere]">{row.environment_name ?? 'None'}</Td>
              <Td className="whitespace-nowrap">
                {row.run_id === report.run.id ? row.name : (
                  <button type="button" className="text-[var(--color-accent-ink)] hover:underline" onClick={() => onOpenRun(row.run_id)}>{row.name}</button>
                )}
                <span className="ml-2"><RunStateChip state={row.state} /></span>
              </Td>
              <CountCells counts={row.counts} />
            </tr>
          ))}
        </tbody>
      </Table>
    </Section>
  )
}

function Problems({ report, onOpenCase }: { report: TestPlanRunReport; onOpenCase: (itemId: string) => void }) {
  return (
    <Section name="problems" title="Failed and blocked" subtitle={shownOf(report.problems.length, report.problems_total, 'test case')}>
      {report.problems.length === 0 ? (
        <p className="m-0 px-4 py-6 text-sm text-[var(--color-text-muted)]">{NO_PROBLEMS}</p>
      ) : (
        <Table density="dense">
          <thead><tr><Th>Test case</Th><Th>Suite</Th><Th>Result</Th><Th>Notes</Th><Th>Tester</Th><Th>Recorded</Th></tr></thead>
          <tbody>
            {report.problems.map((item) => (
              <tr key={item.id} className="table-row" data-run-report-problem={item.id}>
                <Td className="max-w-xs [overflow-wrap:anywhere]">
                  <button type="button" className="text-left text-[var(--color-text)] hover:underline" onClick={() => onOpenCase(item.id)}>{item.case_title}</button>
                </Td>
                <Td className={`${MUTED} [overflow-wrap:anywhere]`}>{item.suite_name || '—'}</Td>
                <Td className="whitespace-nowrap"><RunStatusChip status={item.status} /></Td>
                <Td className={`max-w-md ${MUTED}`}><span className="line-clamp-3 whitespace-pre-line [overflow-wrap:anywhere]">{item.notes || '—'}</span></Td>
                <Td className={`${MUTED} [overflow-wrap:anywhere]`}>{item.executed_by_name ?? '—'}</Td>
                <Td className={`whitespace-nowrap ${MUTED}`}>{fmtDateTime(item.executed_at ?? undefined)}</Td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Section>
  )
}

interface RunReportProps {
  runId: string
  /** Open one of its test cases in the run's list. */
  onOpenCase: (itemId: string) => void
  /** Open a run that was started together with this one. */
  onOpenRun: (runId: string) => void
  /** Show the test cases assigned to a person in the run's list. */
  onOpenPerson: (person: { id: string; name: string }) => void
}

export default function RunReport({ runId, onOpenCase, onOpenRun, onOpenPerson }: RunReportProps) {
  const { data: report, error, mutate } = usePlanRunReport(runId)
  const model = useMemo(() => (report ? buildBurndownModel(report.burndown) : null), [report])

  if (error && !report) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!report || !model) return <div className="flex justify-center py-12"><LoadingSpinner /></div>

  return (
    <div className="flex flex-col gap-4" data-plan-run-report={runId}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="m-0 text-xs text-[var(--color-text-muted)]">As of {fmtDateTime(report.generated_at)}</p>
        <DataExportMenu
          name="plan-run-results" label={RUN_RESULTS_LABEL} menuLabel={RUN_RESULTS_MENU_LABEL} note={RUN_RESULTS_NOTE}
          options={runResultsExportOptions(report.run.plan_id, runId)} failedText={PLAN_RESULTS_FAILED}
        />
      </div>
      {model.rows.length > 0 && (
        <BurndownChartFrame title={BURNDOWN_TITLE} headingLevel={3} state={readyState(model)} model={model} takeaway={burndownText(report.run)} />
      )}
      <Problems report={report} onOpenCase={onOpenCase} />
      <Suites report={report} />
      <People report={report} onOpenPerson={onOpenPerson} />
      <Environments report={report} onOpenRun={onOpenRun} />
    </div>
  )
}
