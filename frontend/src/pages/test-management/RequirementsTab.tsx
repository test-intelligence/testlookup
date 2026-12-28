/**
 * The Requirements section (under More ▾, TM-7): the project's requirements
 * with the test cases that cover them and what closed test plan runs say, as
 * a list or as a grid against the test cases, for today, one release or one
 * baseline. One of them open is `?req=<key>`, so it can be linked.
 *
 * Every member reads. Adding, changing and retiring one, and choosing where
 * keys are looked up, need `requirement.write` (a QA lead or a product
 * manager), as the server asks. Off for the project, the section says so and
 * asks the server nothing.
 */
import { useState } from 'react'
import { Grid3x3, ListChecks, List, Plus } from 'lucide-react'
import DataUnavailable from '@/components/ui/DataUnavailable'
import EmptyState from '@/components/ui/EmptyState'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import Pagination from '@/components/ui/Pagination'
import { Table, Th } from '@/components/ui/Table'
import { useDetailParam } from '@/components/ui/inPage/useDetailParam'
import { useFeatureFlagStatus } from '@/hooks/useFeatureFlags'
import { useMyPermissions } from '@/hooks/useMyPermissions'
import { useReleases } from '@/hooks/useReleases'
import { useRequirementMatrix } from '@/hooks/useRequirements'
import { useBaselines } from '@/hooks/useTestManagement'
import type { RequirementCoverage, RequirementMatrixItem, RequirementResult } from '@/types/requirements'
import { formatNumber } from '@/utils/formatters'
import DataExportMenu from './DataExportMenu'
import RequirementDetail from './RequirementDetail'
import RequirementForm from './RequirementForm'
import RequirementGrid from './RequirementGrid'
import RequirementLookup from './RequirementLookup'
import RetiredRequirements from './RetiredRequirements'
import {
  REQUIREMENTS_EXPORT_LABEL,
  REQUIREMENTS_EXPORT_MENU_LABEL,
  REQUIREMENTS_EXPORT_NOTE,
  TRACEABILITY_EXPORT_FAILED,
  traceabilityExportOptions,
} from './dataExportModel'
import { fmtDateTime } from './format'
import {
  COVERAGES,
  COVERAGE_LABELS,
  NOTHING_MATCHES,
  PAGE,
  REQUIREMENTS_INTRO,
  REQUIREMENTS_NEED_PROJECT,
  REQUIREMENTS_NONE_TEXT,
  REQUIREMENTS_NONE_TITLE,
  REQUIREMENTS_OFF_TEXT,
  REQUIREMENTS_OFF_TITLE,
  RESULTS,
  RESULT_LABELS,
  RESULT_TEXT,
  TRUNCATED_TEXT,
  casesLine,
  countsLine,
  resultsLine,
  runLine,
  trackerLine,
  unrecordedLine,
} from './requirementMatrixModel'
import { CoverageChip, OutsideLink, ResultChip } from './requirementUi'
import { REQUIREMENT_KEY_MAX } from './requirementsModel'

const ICON = <ListChecks className="h-10 w-10" />
const acceptKey = (raw: string): boolean => raw.trim().length > 0 && raw.length <= REQUIREMENT_KEY_MAX

function Row({ item, measured, onOpen }: { item: RequirementMatrixItem; measured: boolean; onOpen: () => void }) {
  const tracker = trackerLine(item.tracker)
  // The case the result comes from: the server lists the one that needs attention first.
  const latest = item.cases.find((cell) => cell.run && cell.link_type !== 'related')
  return (
    <tr className="table-row cursor-pointer" data-requirement-row={item.normalized_key} onClick={onOpen}>
      <td className="td max-w-xl [overflow-wrap:anywhere]">
        <span className="flex items-center gap-2">
          <button type="button" className="text-left font-mono text-xs text-[var(--color-accent-ink)] hover:underline" onClick={(event) => { event.stopPropagation(); onOpen() }}>
            {item.key}
          </button>
          <OutsideLink href={item.external_url ?? item.tracker?.url} title={`Open ${item.key}`} />
        </span>
        {item.title && <span className="block text-[var(--color-text)]">{item.title}</span>}
        {tracker && <span className="block text-xs text-[var(--color-text-muted)]">{tracker}</span>}
      </td>
      <td className="td"><CoverageChip state={item.coverage} /></td>
      <td className="td td-num whitespace-nowrap">{casesLine(item)}</td>
      {measured && (
        <>
          <td className="td">
            {item.result && <ResultChip state={item.result} />}
            {item.covering_cases > 1 && item.result !== 'not_run' && (
              <span className="mt-0.5 block whitespace-nowrap text-xs text-[var(--color-text-muted)]">{countsLine(item.result_counts)}</span>
            )}
          </td>
          <td className="td text-[var(--color-text-secondary)] [overflow-wrap:anywhere]">
            {latest?.run ? (
              <>
                {runLine(latest)}
                {latest.run.executed_at && <span className="block text-xs text-[var(--color-text-muted)]">{fmtDateTime(latest.run.executed_at)}</span>}
              </>
            ) : '—'}
          </td>
        </>
      )}
    </tr>
  )
}

function Requirements({ projectId }: { projectId: string }) {
  const { can } = useMyPermissions(projectId)
  const canWrite = can('requirement.write')
  const baselinesOn = useFeatureFlagStatus('test_baselines') === true
  const detail = useDetailParam('req', { accept: acceptKey })
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [asked, setAsked] = useState('')
  const [releaseId, setReleaseId] = useState('')
  const [baselineId, setBaselineId] = useState('')
  const [coverage, setCoverage] = useState<RequirementCoverage | ''>('')
  const [result, setResult] = useState<RequirementResult | ''>('')
  const [grid, setGrid] = useState(false)
  const [open, setOpen] = useState<'add' | 'retired' | null>(null)
  const { data: releases } = useReleases()
  const { data: baselines } = useBaselines(baselinesOn ? projectId : null, 1, 200)
  const scope = { release_id: releaseId || undefined, baseline_id: baselineId || undefined }
  const { data, error, mutate } = useRequirementMatrix(projectId, {
    ...scope, q: asked || undefined, coverage: coverage || undefined, result: result || undefined, page, size: PAGE,
  })
  const filter = (patch: () => void) => { patch(); setPage(1) }

  if (open === 'add') {
    return <RequirementForm projectId={projectId} onClose={() => setOpen(null)} onSaved={(made) => { setOpen(null); detail.open(made.normalized_key) }} />
  }
  if (open === 'retired') return <RetiredRequirements projectId={projectId} canWrite={canWrite} onBack={() => setOpen(null)} />
  if (detail.id) {
    return <RequirementDetail key={detail.id} projectId={projectId} requirementKey={detail.id} scope={scope} canWrite={canWrite} onBack={detail.close} />
  }
  if (error && !data) return <DataUnavailable error={error} onRetry={() => void mutate()} />
  if (!data) return <div className="flex justify-center py-12"><LoadingSpinner /></div>

  const add = canWrite ? (
    <button type="button" className="btn-primary flex items-center gap-2" onClick={() => setOpen('add')}>
      <Plus aria-hidden="true" className="h-4 w-4" /> Add requirement
    </button>
  ) : undefined
  const retired = <button type="button" className="btn-ghost btn-sm" onClick={() => setOpen('retired')}>Retired</button>
  if (data.summary.requirements === 0 && !releaseId && !baselineId) {
    return (
      <div data-requirements="">
        <EmptyState icon={ICON} title={REQUIREMENTS_NONE_TITLE} description={REQUIREMENTS_NONE_TEXT} action={add} />
        <div className="flex justify-center">{retired}</div>
      </div>
    )
  }

  const measured = data.results.measured
  const unrecorded = unrecordedLine(data.cases_without_recorded_links)
  const chip = (chosen: boolean) => (chosen ? 'btn-secondary btn-sm font-semibold' : 'btn-ghost btn-sm')
  const byResult = data.summary.result
  return (
    <div className="space-y-4" data-requirements="">
      <div className="flex flex-wrap items-start gap-3">
        <p className="m-0 min-w-0 flex-1 text-sm text-[var(--color-text-secondary)]">{REQUIREMENTS_INTRO}</p>
        <DataExportMenu
          name="requirements" label={REQUIREMENTS_EXPORT_LABEL} menuLabel={REQUIREMENTS_EXPORT_MENU_LABEL} note={REQUIREMENTS_EXPORT_NOTE}
          failedText={TRACEABILITY_EXPORT_FAILED} options={traceabilityExportOptions(projectId, { releaseId, baselineId })}
        />
        {add}
      </div>
      <RequirementLookup projectId={projectId} canEdit={canWrite} />

      <div className="flex flex-wrap items-center gap-2" data-requirement-filters="">
        <select className="input w-auto max-w-64" aria-label="Release" value={releaseId} onChange={(event) => filter(() => setReleaseId(event.target.value))}>
          <option value="">All releases</option>
          {(releases?.items ?? []).filter((release) => !release.project_id || release.project_id === projectId).map((release) => (
            <option key={release.id} value={release.id}>{release.name}</option>
          ))}
        </select>
        {(baselines?.items.length ?? 0) > 0 && (
          <select className="input w-auto max-w-64" aria-label="Test cases of" value={baselineId} onChange={(event) => filter(() => setBaselineId(event.target.value))}>
            <option value="">Test cases as they are now</option>
            {baselines?.items.map((baseline) => <option key={baseline.id} value={baseline.id}>Baseline: {baseline.name}</option>)}
          </select>
        )}
        <select
          className="input w-auto" aria-label="Coverage" value={coverage}
          onChange={(event) => filter(() => setCoverage(event.target.value as RequirementCoverage | ''))}
        >
          <option value="">Any coverage</option>
          {COVERAGES.map((state) => <option key={state} value={state}>{COVERAGE_LABELS[state]} ({formatNumber(data.summary.coverage[state])})</option>)}
        </select>
        <form className="flex items-center gap-2" onSubmit={(event) => { event.preventDefault(); filter(() => setAsked(search.trim())) }}>
          <input
            type="search" className="input w-64" aria-label="Search requirements" placeholder="Search key or title" maxLength={200} value={search}
            onChange={(event) => { setSearch(event.target.value); if (!event.target.value) filter(() => setAsked('')) }}
          />
          <button type="submit" className="btn-secondary btn-sm">Search</button>
        </form>
        <span className="ml-auto">{retired}</span>
        <div className="flex items-center gap-1" role="group" aria-label="Show as">
          <button type="button" aria-pressed={!grid} className={`${chip(!grid)} inline-flex items-center gap-1.5`} onClick={() => setGrid(false)}>
            <List aria-hidden="true" className="h-3.5 w-3.5" /> List
          </button>
          <button type="button" aria-pressed={grid} className={`${chip(grid)} inline-flex items-center gap-1.5`} onClick={() => setGrid(true)}>
            <Grid3x3 aria-hidden="true" className="h-3.5 w-3.5" /> Grid
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2" data-requirement-results="">
        {byResult && (
          <>
            <button type="button" aria-pressed={result === ''} className={chip(result === '')} onClick={() => filter(() => setResult(''))}>
              All {formatNumber(data.summary.requirements)}
            </button>
            {RESULTS.filter((state) => byResult[state] > 0 || result === state).map((state) => (
              <button
                key={state} type="button" aria-pressed={result === state} title={RESULT_TEXT[state]} className={chip(result === state)}
                data-requirement-result={state} onClick={() => filter(() => setResult(state))}
              >
                {RESULT_LABELS[state]} {formatNumber(byResult[state])}
              </button>
            ))}
          </>
        )}
        <p className="m-0 text-sm text-[var(--color-text-secondary)]" data-requirement-scope="">{resultsLine(data)}</p>
      </div>
      {unrecorded && <p className="mt-0 text-sm text-[var(--color-text-secondary)]" data-requirement-unrecorded="">{unrecorded}</p>}
      {data.truncated && <p role="note" className="mt-0 text-xs text-[var(--color-text-muted)]">{TRUNCATED_TEXT}</p>}

      {data.items.length === 0 ? (
        <p className="m-0 card py-8 text-center text-sm text-[var(--color-text-muted)]">{NOTHING_MATCHES}</p>
      ) : grid ? (
        <>
          <RequirementGrid items={data.items} measured={measured} onOpen={detail.open} />
          <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />
        </>
      ) : (
        <div className="card overflow-x-auto p-0">
          <Table density="dense" data-requirement-list="">
            <thead>
              <tr>
                <Th>Requirement</Th><Th>Coverage</Th><Th numeric>Test cases</Th>
                {measured && <><Th>Result</Th><Th>Last result in</Th></>}
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <Row key={item.normalized_key} item={item} measured={measured} onOpen={() => detail.open(item.normalized_key)} />
              ))}
            </tbody>
          </Table>
          <Pagination page={data.page} pages={data.pages} total={data.total} onChange={setPage} />
        </div>
      )}
    </div>
  )
}

export default function RequirementsTab({ projectId }: { projectId: string | null }) {
  const enabled = useFeatureFlagStatus('test_case_requirement_traceability')
  if (!projectId) return <EmptyState icon={ICON} title="Choose a project" description={REQUIREMENTS_NEED_PROJECT} />
  if (enabled === undefined) return <div className="flex justify-center py-12"><LoadingSpinner /></div>
  if (!enabled) return <EmptyState icon={ICON} title={REQUIREMENTS_OFF_TITLE} description={REQUIREMENTS_OFF_TEXT} />
  return <Requirements projectId={projectId} />
}
