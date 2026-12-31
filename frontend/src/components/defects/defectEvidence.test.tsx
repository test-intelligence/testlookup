/**
 * Issue 994: "Open in Failures" must land on an address the Failures page
 * READS. The page's Groups tab (its default) opens a failure group's rows
 * from `rows=by~failures-groups&rows=error_signature~<signature>`; this file
 * renders the real section (real `useDrillPath`, real router) at the address
 * `failureGroupHref` builds and expects its rows panel open on that
 * signature. A parameter the page ignores, or a renamed rows owner, fails it.
 */
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChartAnnouncerProvider } from '@/components/charts/ChartAnnouncer'
import { failureGroupsResponse } from '@/components/charts/failureGroups/failureGroups.fixtures'
import FailureGroupsSection from '@/components/reports/catalogue/FailureGroupsSection'
import type { RowsPanelProps } from '@/components/reports/catalogue/RowsPanel.model'
import { ownedRows, parseDrillParams, writeDrillParams } from '@/hooks/useDrillPath'
import { __resetChartConcurrency } from '@/services/chartApi'
import {
  FAILURE_GROUPS_ROWS_OWNER, failureGroupHref, hasEvidenceKeys, runAnalysisHref, runHref, testResultHref,
} from './defectEvidence'

const get = vi.hoisted(() => vi.fn())
vi.mock('@/services/api', () => ({ api: { get } }))
vi.mock('@/components/reports/catalogue/useEverHadRun', () => ({ useEverHadRun: (enabled: boolean) => (enabled ? true : null) }))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: (selector: (state: { activeProjectId: string }) => unknown) => selector({ activeProjectId: 'p1' }),
}))
vi.mock('@/hooks/useReleaseScope', () => ({ useReleaseScope: () => null }))
// The rows panel's own request is not what is under test: record what the section opens it with.
const rowsPanels = vi.hoisted(() => [] as RowsPanelProps[])
vi.mock('@/components/reports/catalogue/RowsPanel', () => ({
  default: (props: RowsPanelProps) => {
    rowsPanels.push(props)
    return props.selectors.length > 0 ? <div data-testid="rows-panel">{props.selectors.map((s) => `${s.dimension}=${s.value}`).join(',')}</div> : null
  },
}))

const SIGNATURE = 'timeouterror: gateway took # ms at #'

beforeEach(() => {
  rowsPanels.length = 0
  get.mockReset()
  get.mockImplementation(() => Promise.resolve({ data: failureGroupsResponse({ groups: 3 }), headers: { 'x-request-id': 'req-1' } }))
  __resetChartConcurrency()
})

async function openFailuresAt(href: string) {
  render(
    <MemoryRouter initialEntries={[href]}>
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 2000, revalidateOnFocus: false }}>
        <ChartAnnouncerProvider><FailureGroupsSection days={30} suiteFilter={null} /></ChartAnnouncerProvider>
      </SWRConfig>
    </MemoryRouter>,
  )
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)) })
}

describe('Open in Failures', () => {
  it('builds the address the drill reader accepts whole, owned by the Failures groups section', () => {
    const href = failureGroupHref(SIGNATURE) as string
    expect(href.startsWith('/failures?')).toBe(true)
    const query = href.slice(href.indexOf('?') + 1)
    const parsed = parseDrillParams(query)
    expect(parsed.dropped).toEqual([])
    expect(parsed.rowsOwner).toBe(FAILURE_GROUPS_ROWS_OWNER)
    expect(ownedRows(parsed, 'failures-groups')).toEqual([{ dimension: 'error_signature', value: SIGNATURE }])
    // Byte for byte what the section itself writes when a group's rows are opened by a click.
    expect(query).toBe(
      writeDrillParams('', { rows: [{ dimension: 'error_signature', value: SIGNATURE }], rowsOwner: 'failures-groups' }).toString(),
    )
    // No tab is named: Groups is the page's default tab, and this owner is not one that moves a link to another tab.
    expect(new URLSearchParams(query).has('tab')).toBe(false)
  })

  it('the Failures groups section, opened at that address, opens the rows of that failure group', async () => {
    await openFailuresAt(failureGroupHref(SIGNATURE) as string)
    expect(screen.getByTestId('rows-panel')).toHaveTextContent(`error_signature=${SIGNATURE}`)
    const last = rowsPanels[rowsPanels.length - 1]
    expect(last.chart).toEqual({ metric: 'failures', groupBy: ['error_signature'] })
  })

  it('the same section ignores an address written for another owner or with a made-up parameter', async () => {
    await openFailuresAt(`/failures?rows=by~somewhere-else&rows=error_signature~${encodeURIComponent(SIGNATURE)}`)
    expect(screen.queryByTestId('rows-panel')).toBeNull()
    await openFailuresAt(`/failures?defect=d-1&signature=${encodeURIComponent(SIGNATURE)}`)
    expect(screen.queryByTestId('rows-panel')).toBeNull()
  })

  it('a signature with characters a URL reserves survives the round trip', () => {
    const odd = 'expected "a&b" = #% ~ <x> + y'
    const href = failureGroupHref(odd) as string
    expect(ownedRows(parseDrillParams(href.slice(href.indexOf('?') + 1)), 'failures-groups')).toEqual([{ dimension: 'error_signature', value: odd }])
  })

  it('no signature, no address', () => {
    expect(failureGroupHref(null)).toBeNull()
    expect(failureGroupHref(undefined)).toBeNull()
    expect(failureGroupHref('   ')).toBeNull()
  })
})

describe('the other addresses of a defect', () => {
  it('the run, its analysis and the test result, each null without what it needs', () => {
    expect(runHref('run 1')).toBe('/runs/run%201')
    expect(runAnalysisHref('run-1')).toBe('/runs/run-1?tab=analysis')
    expect(testResultHref('run-1', 'case/1')).toBe('/runs/run-1/tests/case%2F1')
    expect([runHref(null), runAnalysisHref(undefined), testResultHref('run-1', null), testResultHref(null, 'case-1')]).toEqual([null, null, null, null])
  })

  it('knows a row from a server that sends no evidence', () => {
    const base = { id: 'd', created_at: '2026-10-15T00:00:00Z', resolution_status: 'OPEN' }
    expect(hasEvidenceKeys(base as never)).toBe(false)
    expect(hasEvidenceKeys({ ...base, run_id: null } as never)).toBe(true)
  })
})
