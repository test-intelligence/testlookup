/**
 * A release's detail, driven through the real release and run hooks against an
 * in-memory server: phases, linked runs, the production outcome, a hold and
 * "Mark as Released". What the page shows after a write is what it re-read.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { RouterProvider, createMemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { placeRetentionHold } from '@/services/retentionHoldService'
import { releasesService } from '@/services/releasesService'
import { runsService } from '@/services/runsService'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import { useReleaseStore } from '@/store/releaseStore'
import type { LinkedRun, ReleaseDetail, ReleasePhase } from '@/types/releases'
import ReleasesPage from './ReleasesPage'

vi.mock('@/services/releasesService', () => ({
  releasesService: {
    list: vi.fn(), get: vi.fn(), update: vi.fn(), addPhase: vi.fn(), updatePhase: vi.fn(), deletePhase: vi.fn(),
    linkRun: vi.fn(), unlinkRun: vi.fn(), markOutcome: vi.fn(), clonePhases: vi.fn(), evaluateGate: vi.fn(),
    getGate: vi.fn(), getGateBaseline: vi.fn(), getPhaseGates: vi.fn(),
  },
}))
vi.mock('@/services/runsService', () => ({ runsService: { list: vi.fn() } }))
vi.mock('@/services/retentionHoldService', () => ({ placeRetentionHold: vi.fn() }))
vi.mock('@/components/compliance/CompliancePackPanel', () => ({ default: () => null }))
vi.mock('@/hooks/useProjectCompliancePacks', () => ({
  useProjectCompliancePacks: () => ({ packs: [], total: 0, isLoading: false, isError: false, refresh: vi.fn() }),
}))
vi.mock('@/hooks/useActivityFeed', () => ({ useActivityFeed: () => ({ events: [], isLoading: false, error: undefined }) }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const svc = vi.mocked(releasesService)
const A = 'aaaaaaaa-0000-4000-8000-00000000000a'
const phase = (id: string, name: string, status: string) =>
  ({ id, release_id: A, name, phase_type: 'qa_testing', status, order_index: 1, planned_start: null, planned_end: null }) as unknown as ReleasePhase
const run = (n: number) => ({
  id: `run-${n}`, build_number: `#${n}`, created_at: '2026-10-01T18:00:00Z', passed_tests: 9, failed_tests: 1, total_tests: 10,
}) as unknown as LinkedRun
const refusal = (detail?: unknown) => Object.assign(new Error('refused'), { response: { status: 400, data: { detail } } })

/** The release the server holds; a write below changes it, and the page has to read it again to show it. */
let stored: ReleaseDetail
const change = (over: Partial<ReleaseDetail>) => { stored = { ...stored, ...over } }

const initial = useProjectStore.getState()
const initialRelease = useReleaseStore.getState()
beforeEach(() => {
  vi.resetAllMocks()
  const project = { id: 'proj-1', name: 'Project One' }
  useProjectStore.setState({ activeProjectId: 'proj-1', activeProject: project as never, projects: [project] as never })
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
  stored = {
    id: A, project_id: 'proj-1', name: 'Checkout 2.5', version: '2.5.0', description: null, status: 'in_progress', planned_date: null,
    released_at: null, created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', owner: null, gate: null,
    phases: [phase('ph-1', 'Regression', 'in_progress')], linked_runs: [run(1)], outcomes: [],
    metrics: { total_runs: 1, total_tests: 10, total_passed: 9, total_failed: 1, avg_pass_rate: 90 },
  } as unknown as ReleaseDetail
  svc.get.mockImplementation(async () => stored)
  svc.list.mockImplementation(async () => ({ items: [stored], total: 1 }))
  svc.getGate.mockResolvedValue(null)
  svc.getGateBaseline.mockResolvedValue({ comparable: false, reason: 'no baseline' } as never)
  svc.getPhaseGates.mockResolvedValue({ phases: [] } as never)
  vi.mocked(runsService.list).mockResolvedValue({ items: [run(7), run(8)] } as never)
})
afterEach(() => {
  useAuthStore.setState({ user: null })
  useProjectStore.setState(initial)
  useReleaseStore.setState(initialRelease)
})

/** The release's own page, once its detail is there. */
async function open(path = `/releases/${A}`) {
  const router = createMemoryRouter(
    [{ path: '/releases', element: <ReleasesPage /> }, { path: '/releases/:releaseId', element: <ReleasesPage /> }, { path: '/runs/:runId', element: <p>RUN PAGE</p> }],
    { initialEntries: [path] },
  )
  render(<SWRConfig value={{ provider: () => new Map(), shouldRetryOnError: false }}><RouterProvider router={router} /></SWRConfig>)
  await screen.findByRole('heading', { name: /^Linked Test Runs/ })
  return router
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const row = (id: string) => document.getElementById(`phase-${id}`)

describe('Add Phase', () => {
  beforeEach(() => {
    svc.addPhase.mockImplementation(async (_id, body) => {
      const added = { ...phase('ph-2', body.name as string, 'pending'), phase_type: body.phase_type as string }
      change({ phases: [...stored.phases, added] })
      return added
    })
  })

  it('sends the trimmed name with its type, closes the form and shows the new phase', async () => {
    await open()
    click('Add Phase')
    type('Phase Name', '  Sign-off ')
    type('Type', 'uat')
    click('Add Phase')
    await waitFor(() => expect(row('ph-2')).toHaveTextContent('Sign-offUATpending'))
    expect(svc.addPhase.mock.calls).toEqual([[A, { name: 'Sign-off', phase_type: 'uat', status: 'pending' }]])
    expect(screen.queryByLabelText('Phase Name')).toBeNull()
    expect(toast.success).toHaveBeenCalledWith('Phase "Sign-off" added')
  })

  it('Enter adds; a name the release already has (any case) is refused before a request', async () => {
    await open()
    click('Add Phase')
    const name = screen.getByLabelText('Phase Name')
    type('Phase Name', 'REGRESSION')
    fireEvent.keyDown(name, { key: 'Enter' })
    expect(screen.getByText('A phase with this name already exists in this release.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add Phase' })).toBeDisabled()
    expect(svc.addPhase).not.toHaveBeenCalled()
    type('Phase Name', 'Regression 2')
    fireEvent.keyDown(name, { key: 'Enter' })
    await waitFor(() => expect(row('ph-2')).toHaveTextContent('Regression 2'))
    expect(svc.addPhase).toHaveBeenCalledTimes(1)
  })

  it.each([['Escape', () => fireEvent.keyDown(screen.getByLabelText('Phase Name'), { key: 'Escape' })], ['Cancel', () => click('Cancel')]])(
    '%s drops what was typed', async (_label, leave) => {
      await open()
      click('Add Phase')
      type('Phase Name', 'Half typed')
      leave()
      click('Add Phase')
      expect(screen.getByLabelText('Phase Name')).toHaveValue('')
      expect(svc.addPhase).not.toHaveBeenCalled()
    })

  it.each([['the server’s sentence', 'The release is held'], ['a plain message', undefined]])('a refusal shows %s and keeps the form', async (_label, detail) => {
    svc.addPhase.mockRejectedValue(refusal(detail))
    await open()
    click('Add Phase')
    type('Phase Name', 'UAT')
    click('Add Phase')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail ?? 'Failed to add phase'))
    expect(screen.getByLabelText('Phase Name')).toHaveValue('UAT')
    expect(screen.getByRole('button', { name: 'Add Phase' })).toBeEnabled()
  })
})

describe('a phase that exists', () => {
  const status = () => screen.getByRole('combobox', { name: 'Status of phase Regression' })

  it('completing the last one is sent quietly and says the release can now be marked as Released', async () => {
    svc.updatePhase.mockImplementation(async (_release, id, body) => {
      change({ phases: [phase(id, 'Regression', body.status as string)] })
      return { ...stored.phases[0], all_phases_completed: true }
    })
    await open()
    fireEvent.change(status(), { target: { value: 'completed' } })
    await waitFor(() => expect(status()).toHaveValue('completed'))
    expect(svc.updatePhase.mock.calls).toEqual([[A, 'ph-1', { status: 'completed' }, { suppressToast: true }]])
    expect(toast.success).toHaveBeenCalledWith('All phases completed! You can now mark this release as Released.')
    expect(screen.getByRole('button', { name: 'Mark as Released' })).toBeEnabled()
  })

  it('Remove asks first: Cancel sends nothing, and a refused removal keeps the phase', async () => {
    svc.deletePhase.mockRejectedValue(refusal())
    await open()
    const ask = () => {
      click('Remove phase Regression')
      return within(screen.getByRole('group', { name: 'Remove phase "Regression"?' }))
    }
    fireEvent.click(ask().getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group', { name: /^Remove phase/ })).toBeNull()
    expect(svc.deletePhase).not.toHaveBeenCalled()
    fireEvent.click(ask().getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to delete phase'))
    expect(row('ph-1')).toBeInTheDocument()
  })
})

describe('Mark as Released', () => {
  beforeEach(() => change({ phases: [phase('ph-1', 'Regression', 'completed'), phase('ph-2', 'UAT', 'skipped')] }))

  it('is offered only once every phase is completed or skipped, and is gone when the release is released', async () => {
    svc.update.mockImplementation(async (_id, body) => { change(body as Partial<ReleaseDetail>); return stored })
    await open()
    click('Mark as Released')
    await waitFor(() => expect(screen.queryByRole('button', { name: /Mark as Released|Marking/ })).toBeNull())
    expect(svc.update.mock.calls).toEqual([[A, { status: 'released' }]])
    expect(toast.success).toHaveBeenCalledWith('Release marked as Released')
  })

  it('is not offered while one phase is still open', async () => {
    change({ phases: [...stored.phases, phase('ph-3', 'Staging', 'pending')] })
    await open()
    expect(screen.queryByRole('button', { name: 'Mark as Released' })).toBeNull()
  })

  it.each([['Cannot mark as released — 1 phase(s) not completed: UAT'], [undefined]])('a refusal (%s) is said and can be tried again', async (detail) => {
    svc.update.mockRejectedValue(refusal(detail))
    await open()
    click('Mark as Released')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail ?? 'Failed to mark as released'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark as Released' })).toBeEnabled())
  })
})

describe('Linked Test Runs', () => {
  const heading = (n: number) => screen.findByRole('heading', { name: `Linked Test Runs (${n})` })

  it('links the chosen run to the chosen phase, then shows it in the table', async () => {
    svc.linkRun.mockImplementation(async () => { change({ linked_runs: [run(1), run(8)] }); return {} as never })
    await open()
    click('Link Run')
    const form = within(screen.getByRole('region', { name: 'Link Test Run' }))
    // Nothing chosen yet: there is nothing to send.
    expect(form.getByRole('button', { name: 'Link Run' })).toBeDisabled()
    await form.findByRole('option', { name: '#8 — Oct 1, 2026' })
    type('Test Run', 'run-8')
    type('Phase (optional)', 'ph-1')
    fireEvent.click(form.getByRole('button', { name: 'Link Run' }))
    await heading(2)
    expect(svc.linkRun.mock.calls).toEqual([[A, 'run-8', 'ph-1']])
    expect(screen.queryByRole('region', { name: 'Link Test Run' })).toBeNull()
    expect(screen.getByRole('button', { name: '#8' })).toBeInTheDocument()
    expect(toast.success).toHaveBeenCalledWith('Test run linked to release')
  })

  it('a refused link keeps the form and its choice; without a phase none is sent', async () => {
    svc.linkRun.mockRejectedValue(refusal())
    await open()
    click('Link Run')
    const form = within(screen.getByRole('region', { name: 'Link Test Run' }))
    await form.findByRole('option', { name: /^#7/ })
    type('Test Run', 'run-7')
    fireEvent.click(form.getByRole('button', { name: 'Link Run' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to link run'))
    expect(svc.linkRun.mock.calls).toEqual([[A, 'run-7', undefined]])
    expect(screen.getByLabelText('Test Run')).toHaveValue('run-7')
    fireEvent.click(form.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name: 'Link Test Run' })).toBeNull()
  })

  it('a refused unlink keeps the run; its build number opens the run', async () => {
    svc.unlinkRun.mockRejectedValue(refusal())
    const router = await open()
    click('Unlink run #1')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to unlink run'))
    expect(svc.unlinkRun.mock.calls).toEqual([[A, 'run-1']])
    click('#1')
    expect(await screen.findByText('RUN PAGE')).toBeInTheDocument()
    expect(router.state.location.pathname).toBe('/runs/run-1')
  })

  it('pages by 25, and falls back a page when unlinking empties the last one', async () => {
    change({ linked_runs: Array.from({ length: 26 }, (_, i) => run(i + 1)) })
    svc.unlinkRun.mockImplementation(async () => { change({ linked_runs: stored.linked_runs.slice(0, 25) }); return undefined as never })
    await open()
    expect(screen.getAllByRole('button', { name: /^Unlink run/ })).toHaveLength(25)
    click('Next page')
    expect(screen.getAllByRole('button', { name: /^Unlink run/ })).toHaveLength(1)
    click('Unlink run #26')
    await heading(25)
    expect(screen.getAllByRole('button', { name: /^Unlink run/ })).toHaveLength(25)
  })
})

describe('Production outcome', () => {
  it('needs a reason of 3 characters, not counting the spaces around it', async () => {
    await open()
    type('Reason', '  no ')
    click('Record rollback')
    expect(toast.error).toHaveBeenCalledWith('Add a reason before recording the release outcome')
    expect(svc.markOutcome).not.toHaveBeenCalled()
  })

  it('a rollback is recorded with its reason, listed, and the field is cleared', async () => {
    svc.markOutcome.mockImplementation(async (_id, outcome_kind, reason) => {
      const outcome = { id: 'o-1', outcome_kind, reason, marked_at: '2026-10-05T12:00:00Z' }
      change({ outcomes: [outcome] as never })
      return outcome as never
    })
    await open()
    type('Reason', ' Payments failed ')
    click('Record rollback')
    expect(await screen.findByText('Payments failed', { selector: 'li p' })).toBeInTheDocument()
    expect(svc.markOutcome.mock.calls).toEqual([[A, 'rollback', 'Payments failed']])
    expect(toast.success).toHaveBeenCalledWith('Rollback recorded')
    expect(screen.getByLabelText('Reason')).toHaveValue('')
  })

  it.each([['Outcomes are recorded after release'], [undefined]])('a refusal (%s) keeps the typed reason', async (detail) => {
    svc.markOutcome.mockRejectedValue(refusal(detail))
    await open()
    type('Reason', 'Payments failed')
    click('Mark incident')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(detail ?? 'Failed to record release outcome'))
    expect(screen.getByLabelText('Reason')).toHaveValue('Payments failed')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Mark incident' })).toBeEnabled())
  })
})

describe('a release with no phases', () => {
  const OTHER = { id: 'rel-b', project_id: 'proj-1', name: 'Billing 3.0', version: '3.0.0', status: 'planning', phases: [phase('src-1', 'Smoke', 'completed')], owner: null, gate: null }
  beforeEach(() => {
    change({ status: 'planning', phases: [], linked_runs: [] })
    svc.list.mockImplementation(async () => ({ items: [stored, OTHER as never], total: 2 }))
    svc.clonePhases.mockImplementation(async () => { change({ phases: [phase('ph-9', 'Smoke', 'pending')] }); return { created: 1 } as never })
  })

  const abovePhases = () => screen.getByRole('heading', { name: 'Release Phases' }).parentElement as HTMLElement
  const itsCard = () => screen.getByRole('article')

  it.each([['its own page', `/releases/${A}`], ['the pane beside the list', `/releases?open=${A}`]])('copies another release’s phases on %s', async (_label, path) => {
    await open(path)
    fireEvent.click(within(abovePhases()).getByRole('button', { name: 'Copy phases from…' }))
    const form = within(await screen.findByRole('region', { name: 'Copy phases' }))
    await form.findByRole('option', { name: /Billing 3\.0/ })
    const lists = svc.list.mock.calls.length
    fireEvent.click(form.getByRole('button', { name: 'Copy phases' }))
    await waitFor(() => expect(row('ph-9')).toHaveTextContent('Smoke'))
    expect(svc.clonePhases.mock.calls[0]).toEqual([A, expect.objectContaining({ from_release_id: 'rel-b' })])
    expect(screen.queryByRole('region', { name: 'Copy phases' })).toBeNull()
    // The cards beside the pane read the new phase too.
    if (path.includes('open=')) await waitFor(() => expect(svc.list.mock.calls.length).toBeGreaterThan(lists))
  })

  it.each([
    ['Copy phases from…', 'on the release’s card', itsCard, 'Copy phases'], ['Copy phases from…', 'above its phases', abovePhases, 'Copy phases'],
    ['Draft from a PRD…', 'on the release’s card', itsCard, 'Draft phases from a PRD'], ['Draft from a PRD…', 'above its phases', abovePhases, 'Draft phases from a PRD'],
  ])('%s %s opens the form on its page; Cancel closes it', async (button, _label, place, name) => {
    const router = await open()
    fireEvent.click(within(place()).getByRole('button', { name: button }))
    const form = await screen.findByRole('region', { name })
    // The release is already the page: no pane is asked for.
    expect(router.state.location).toMatchObject({ pathname: `/releases/${A}`, search: '' })
    fireEvent.click(within(form).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('region', { name })).toBeNull()
    expect(svc.clonePhases).not.toHaveBeenCalled()
  })
})

it('a hold placed on the release shows at the top of its detail', async () => {
  vi.mocked(placeRetentionHold).mockImplementation(async (_project, body) => {
    change({ holds: [{ hold_id: 'h-1', entity_type: 'release', entity_id: A, reason: body.reason, expires_at: null }] as never })
    return {} as never
  })
  await open()
  const strip = within(screen.getByRole('region', { name: 'Legal hold' }))
  fireEvent.click(strip.getByRole('button', { name: 'Place legal hold' }))
  fireEvent.change(strip.getByLabelText('Reason'), { target: { value: 'Audit 2026' } })
  fireEvent.click(strip.getByRole('button', { name: 'Place legal hold' }))
  expect(await screen.findByText('On legal hold')).toBeInTheDocument()
  expect(placeRetentionHold).toHaveBeenCalledWith('proj-1', { entity_type: 'release', entity_id: A, reason: 'Audit 2026' })
})

it.each([['its own page', `/releases/${A}`], ['the pane', `/releases?open=${A}`]])('Evaluate gate on %s records a verdict for that release', async (_label, path) => {
  svc.evaluateGate.mockResolvedValue({ verdict: 'GO', blocking_reasons: [], scorecard: { pass_rate: 97.5, evidence_count: 40 } } as never)
  await open(path)
  const panel = within(document.getElementById('gate') as HTMLElement)
  fireEvent.click(panel.getByRole('button', { name: 'Evaluate gate' }))
  expect(panel.getByRole('button', { name: 'Evaluating…' })).toBeDisabled()
  await waitFor(() => expect(toast.success).toHaveBeenCalledWith(expect.stringMatching(/Checkout 2\.5.*Go/)))
  expect(svc.evaluateGate.mock.calls).toEqual([[A]])
  await waitFor(() => expect(panel.getByRole('button', { name: 'Evaluate gate' })).toBeEnabled())
})

it('Link Run offers the runs of the release’s own project', async () => {
  change({ project_id: 'proj-9' })
  await open()
  click('Link Run')
  await screen.findByRole('option', { name: /^#7/ })
  expect(vi.mocked(runsService.list).mock.lastCall?.[0]).toBe('proj-9')
})

it('Link Run offers every run of the project, not only those of the release picked in the top bar', async () => {
  useReleaseStore.setState({ activeReleaseId: A, scopedProjectId: 'proj-1' })
  await open()
  click('Link Run')
  await screen.findByRole('option', { name: /^#7/ })
  expect(vi.mocked(runsService.list).mock.lastCall).toEqual(['proj-1', {}])
})
