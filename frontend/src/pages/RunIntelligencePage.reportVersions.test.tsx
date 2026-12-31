/**
 * The versions of a run's decision report: the picker offers the run's own,
 * and choosing one shows that report instead of the latest. The report runs
 * with its real hooks and services; only the HTTP client is a stand-in.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, expect, it, vi } from 'vitest'

import { api } from '@/services/api'
import { RunDecisionReport } from './RunIntelligencePage'

vi.mock('@/services/api', async (original) => ({ ...(await original<object>()), api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))

const get = vi.mocked(api.get)
/** Each run's decisions, version 1 first. */
const DECISIONS: Record<string, string[]> = { 'run-1': ['GO', 'NO_GO'], 'run-2': ['CONDITIONAL_GO'] }
const version = (run: string, n: number) => ({ report_id: `${run}-v${n}`, report_version: n, status: 'published', generated_at: `2026-08-1${n}T12:00:00Z` })
const intelligence = (run: string, n: number) => ({
  run_id: run, intelligence_available: true,
  structured_summary: {
    decision_report: version(run, n),
    decision_report_verification: { status: 'passed', checks: [{ name: 'release_policy_replay', status: 'pass' }] },
    latest_decision_attempt: { pipeline_run_id: 'pipe', status: 'published', verification_status: 'passed', at: '2026-08-12T12:00:00Z' },
    decision_intelligence: {
      schema_version: 1, status: 'complete', generated_at: '2026-08-12T12:00:00Z',
      metrics: { total_tests: 10, passed_tests: 7, failed_tests: 3, broken_tests: 0, pass_rate: 70, failure_cluster_count: 0, flaky_finding_count: 0, test_health_finding_count: 0 },
      failure_clusters: [], deep_findings: {}, flaky_findings: [], test_health_findings: [],
      release_decision: { recommendation: DECISIONS[run][n - 1], risk_score: 40, reasoning: '' },
      quality_review: { missing_or_failed_specialists: [], contradictions: [], gap_report: null, refined_report: null, requires_human_review: false },
      source_stages: ['release_risk'], evidence_bundle_sha256: 'a'.repeat(64),
      verification: { status: 'passed', checks: [{ name: 'durable_snapshot_binding', status: 'pass' }], repairs: [] },
    },
  },
})
let versionsFail: boolean

beforeEach(() => {
  vi.resetAllMocks()
  versionsFail = false
  get.mockImplementation(async (url: string, config) => {
    const run = url.split('/')[4]
    if (url.endsWith('/intelligence')) return { data: intelligence(run, (config?.params as { report_version?: number } | undefined)?.report_version ?? DECISIONS[run].length) }
    if (url.endsWith('/decision-reports')) {
      if (versionsFail) throw new Error('no')
      return { data: DECISIONS[run].map((_decision, i) => version(run, i + 1)).reverse() }
    }
    return { data: undefined }
  })
})

function Address() {
  return <output>{useLocation().search}</output>
}
const show = (address = '?tab=evidence') => {
  const cache = new Map()
  const ui = (run: string) => <SWRConfig value={{ provider: () => cache, dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter initialEntries={[`/runs/run-1${address}`]}><Address /><RunDecisionReport runId={run} /></MemoryRouter></SWRConfig>
  const page = render(ui('run-1'))
  return { go: (run: string) => page.rerender(ui(run)) }
}
const picker = () => screen.findByRole<HTMLSelectElement>('combobox', { name: 'Decision report version' })
const offered = async () => within(await picker()).getAllByRole('option').map((option) => option.textContent?.split(' ')[0])

it('an older version, once chosen, is the report shown and the one in the address', async () => {
  show()
  expect(await screen.findByText('No-Go')).toBeInTheDocument()
  expect(await offered()).toEqual(['v2', 'v1'])
  expect(await picker()).toHaveValue('2')

  fireEvent.change(await picker(), { target: { value: '1' } })
  // Issue 992: the report prints the one verdict vocabulary (Go / Conditional / No-Go), never the stored value.
  expect(await screen.findByText('Go')).toBeInTheDocument()
  expect(screen.queryByText('No-Go')).not.toBeInTheDocument()
  expect(get).toHaveBeenCalledWith('/api/v1/runs/run-1/intelligence', { params: { report_version: 1 } })
  expect(await picker()).toHaveValue('1')
  expect(document.querySelector('output')).toHaveTextContent('?tab=evidence&report_version=1')
})

it('another run offers its own versions', async () => {
  const { go } = show()
  expect(await offered()).toEqual(['v2', 'v1'])
  go('run-2')
  expect(await screen.findByText('Conditional')).toBeInTheDocument()
  await waitFor(async () => expect(await offered()).toEqual(['v1']))
})

it('a report whose versions cannot be read is still shown', async () => {
  versionsFail = true
  show()
  expect(await screen.findByText('No-Go')).toBeInTheDocument()
  expect(screen.queryByRole('combobox', { name: 'Decision report version' })).not.toBeInTheDocument()
})
