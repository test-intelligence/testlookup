/**
 * Inbox › assigned failures, issue 994: the search box, the Age and Test Suite
 * sort and the Triaged filter are asked of the server; a bulk status change
 * asks first with the number of rows, sends the single-row call for each and
 * says how many changed and how many were refused; every change can be
 * undone; "Defect created" opens the defect form with the failure filled in.
 * Real stores, hooks and shared cache; only the services are stubbed.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { analyticsService } from '@/services/analyticsService'
import { myFailuresService } from '@/services/myFailuresService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { MyFailureItem, TriageStatus } from '@/types/myFailures'
import MyFailuresPage from './MyFailuresPage'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/myFailuresService', () => ({
  myFailuresService: { list: vi.fn(), count: vi.fn(), getReassignOptions: vi.fn(), reassign: vi.fn(), updateTriageStatus: vi.fn() },
}))
vi.mock('@/services/analyticsService', () => ({ analyticsService: { createDefect: vi.fn() } }))
vi.mock('@/hooks/useReleases', () => ({ useReleases: () => ({ data: { items: [], total: 0 }, isLoading: false, error: undefined }) }))
vi.mock('@/hooks/useMyExecutions', () => ({ useMyExecutions: () => ({ data: undefined }) }))
vi.mock('./inbox/ApprovalsTab', () => ({ default: () => null, ApprovalsCountBadge: () => null }))
const service = vi.mocked(myFailuresService)
const analytics = vi.mocked(analyticsService)

const failure = (id: string, over: Partial<MyFailureItem> = {}): MyFailureItem => ({
  id, test_name: `test ${id}`, suite_name: 'Checkout', status: 'FAILED', created_at: '2026-10-05T12:00:00Z', test_run_id: 'run-1',
  project_id: 'project-1', navigation_url: `/runs/run-1/tests/${id}`, triage_status: 'PENDING_REVIEW', triage_notes: null, ...over,
})
const refused = (detail?: string) => ({ response: { status: 403, data: { detail } } })

/** Every failure of the project with its status: the list answers the pending or the triaged ones from it. */
let world: MyFailureItem[]
const statusOf = (id: string) => world.find((f) => f.id === id)?.triage_status
/** The server's triage PUT: sets the status, and clears the notes on the way back to pending. */
const triage = async (id: string, body: { status: TriageStatus; notes?: string | null }) => {
  const row = world.find((f) => f.id === id) as MyFailureItem
  row.triage_status = body.status
  row.triage_notes = body.status === 'PENDING_REVIEW' ? null : (body.notes ?? null)
  return row
}

function Where() {
  const where = useLocation()
  return <output data-testid="where">{where.pathname}{where.search}</output>
}
function open(url = '/my-failures', role = 'QA_LEAD') {
  act(() => useAuthStore.setState({ user: { id: 'me', role } as never }))
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={[url]}><Where /><MyFailuresPage /></MemoryRouter>
    </SWRConfig>,
  )
}
const row = async (name: string) => (await screen.findByText(name)).closest('tr') as HTMLTableRowElement
const tick = async (name: string) => fireEvent.click(within(await row(name)).getByRole('checkbox'))
const asked = () => service.list.mock.calls.map(([params]) => ({ q: params.q, triage: params.triage, sort: params.sort, page: params.page }))
const lastAsked = () => asked().slice(-1)[0]
const reportBar = () => screen.getByTestId('inbox-triage-report')
const bulkBar = () => screen.getByTestId('inbox-bulk-bar')
const sent = () => service.updateTriageStatus.mock.calls

beforeEach(() => {
  vi.resetAllMocks()
  useTimeWindowStore.setState({ days: 7 })
  act(() => useProjectStore.setState({ activeProjectId: 'project-1', activeProject: { id: 'project-1', name: 'Web Shop' } as never }))
  world = [failure('pays'), failure('refunds'), failure('ships', { suite_name: 'Delivery' })]
  service.list.mockImplementation(async ({ page = 1, size = 25, triage: view, q }) => {
    const pending = world.filter((f) => f.triage_status === 'PENDING_REVIEW')
    const listed = (view === 'triaged' ? world.filter((f) => f.triage_status !== 'PENDING_REVIEW') : pending)
      .filter((f) => !q || f.test_name.includes(q))
    return {
      items: listed.slice((page - 1) * size, page * size).map((f) => ({ ...f })), total: listed.length, page, size,
      pages: Math.ceil(listed.length / size), unresolved_total: pending.length,
    }
  })
  service.count.mockImplementation(async () => ({ count: world.filter((f) => f.triage_status === 'PENDING_REVIEW').length }))
  service.updateTriageStatus.mockImplementation(triage)
})
afterEach(() => {
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
  })
})

// Issue 1000: a row that opens something must look like it. The name was a plain <div> in a clickable row.
describe('Inbox: a failure\'s test name is a link', () => {
  it('is a link to the failure\'s own address, underlined on hover; the link and the row each open it', async () => {
    open()
    const link = await screen.findByRole('link', { name: 'test pays' })
    expect(link).toHaveAttribute('href', '/runs/run-1/tests/pays')
    expect(link.className).toContain('hover:underline')
    expect(link).toHaveAttribute('title', 'test pays')
    expect(link.closest('td')).toHaveAttribute('data-col', 'test')

    fireEvent.click(link)
    expect(screen.getByTestId('where')).toHaveTextContent('/runs/run-1/tests/pays')
  })

  it('a click elsewhere in the row still opens the same address', async () => {
    open()
    fireEvent.click((await row('test refunds')).querySelector('[data-col="test"]') as HTMLElement)
    expect(screen.getByTestId('where')).toHaveTextContent('/runs/run-1/tests/refunds')
  })
})

describe('Inbox: search, sort and the Triaged filter are asked of the server', () => {
  it('the search box sends what was typed once typing pauses, from page 1; nothing found says what was asked', async () => {
    open()
    await row('test pays')
    expect(lastAsked()).toEqual({ q: undefined, triage: 'pending', sort: undefined, page: 1 })
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search failures' }), { target: { value: '  refunds ' } })
    await waitFor(() => expect(lastAsked()).toMatchObject({ q: 'refunds', page: 1 }))
    await waitFor(() => expect(screen.queryByText('test pays')).toBeNull())
    expect(screen.getByText('test refunds')).toBeInTheDocument()
    // The tab still counts everything waiting, not what the search found.
    expect(screen.getByRole('tab', { name: /Team failures/ })).toHaveTextContent('3')

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search failures' }), { target: { value: 'nothing like it' } })
    expect(await screen.findByText('No failures match "nothing like it"')).toBeInTheDocument()
    expect(screen.queryByText(/caught up|No open team failures/)).toBeNull()
  })

  it('Age sorts oldest first, then newest first, then the list\'s own order; Test Suite sorts A to Z first', async () => {
    open()
    await row('test pays')
    const header = (name: string) => screen.getByRole('columnheader', { name })
    expect(header('Age')).toHaveAttribute('aria-sort', 'none')
    fireEvent.click(within(header('Age')).getByRole('button'))
    await waitFor(() => expect(lastAsked().sort).toBe('oldest'))
    expect(header('Age')).toHaveAttribute('aria-sort', 'descending')
    fireEvent.click(within(header('Age')).getByRole('button'))
    await waitFor(() => expect(lastAsked().sort).toBe('newest'))
    expect(header('Age')).toHaveAttribute('aria-sort', 'ascending')
    fireEvent.click(within(header('Age')).getByRole('button'))
    await waitFor(() => expect(lastAsked().sort).toBeUndefined())

    fireEvent.click(within(header('Test Suite')).getByRole('button'))
    await waitFor(() => expect(lastAsked().sort).toBe('suite_asc'))
    expect(header('Test Suite')).toHaveAttribute('aria-sort', 'ascending')
    expect(header('Age')).toHaveAttribute('aria-sort', 'none')
    fireEvent.click(within(header('Test Suite')).getByRole('button'))
    await waitFor(() => expect(lastAsked().sort).toBe('suite_desc'))
  })

  it('Triaged lists the failures that have a status, each with it; one can be put back to pending', async () => {
    world[1] = failure('refunds', { triage_status: 'REVIEWED_APPROVED', triage_notes: 'known outage', triage_updated_at: new Date(Date.now() - 2 * 3_600_000).toISOString() })
    open()
    await row('test pays')
    expect(screen.queryByText('test refunds')).toBeNull()
    expect(screen.queryByRole('columnheader', { name: 'Status' })).toBeNull()

    fireEvent.click(screen.getByRole('radio', { name: 'Triaged' }))
    const triagedRow = await row('test refunds')
    expect(lastAsked()).toMatchObject({ triage: 'triaged', page: 1 })
    expect(screen.getByTestId('where')).toHaveTextContent('/my-failures?view=triaged')
    expect(screen.queryByText('test pays')).toBeNull()
    expect(screen.getByRole('columnheader', { name: 'Status' })).toBeInTheDocument()
    const status = triagedRow.querySelector('[data-col="triage-status"]') as HTMLElement
    expect(status).toHaveTextContent('No action needed')
    expect(status).toHaveTextContent('2h ago · known outage')
    // The tab keeps counting what is waiting.
    expect(screen.getByRole('tab', { name: /Team failures/ })).toHaveTextContent('2')

    // Its form opens on what it is, spans the eight columns, and offers the way back.
    fireEvent.click(within(triagedRow).getByRole('button', { name: 'Update status' }))
    const form = screen.getByRole('region', { name: 'Update triage status' })
    expect(form.closest('td')).toHaveAttribute('colspan', '8')
    expect(within(form).getByRole('radio', { name: /^No action needed/ })).toBeChecked()
    expect(within(form).getByRole('textbox')).toHaveValue('known outage')
    fireEvent.click(within(form).getByRole('radio', { name: /^Pending review/ }))
    fireEvent.change(within(form).getByRole('textbox'), { target: { value: '' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Update status' }))
    await waitFor(() => expect(sent()).toEqual([['refunds', { status: 'PENDING_REVIEW', notes: null }]]))
    expect(await screen.findByText('No triaged failures')).toBeInTheDocument()
    expect(reportBar()).toHaveTextContent('"test refunds" set to "Pending review".')
    // Nothing to show in Triaged for a failure that went back.
    expect(within(reportBar()).queryByRole('button', { name: 'Show triaged' })).toBeNull()

    fireEvent.click(screen.getByRole('radio', { name: 'Pending review' }))
    expect(await screen.findByText('test refunds')).toBeInTheDocument()
  })

  it('?view=triaged opens on the triaged failures', async () => {
    world[0] = failure('pays', { triage_status: 'FLAKY_TEST' })
    open('/my-failures?view=triaged')
    expect(within(await row('test pays')).getByText('Flaky test')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Triaged' })).toHaveAttribute('aria-checked', 'true')
    expect(asked().every((call) => call.triage === 'triaged')).toBe(true)
  })
})

describe('Inbox: one status change can be undone', () => {
  it('says what was set, Undo sends the failure back to what it was, and Show triaged finds it meanwhile', async () => {
    open()
    fireEvent.click(within(await row('test pays')).getByRole('button', { name: 'Update status' }))
    const form = screen.getByRole('region', { name: 'Update triage status' })
    fireEvent.click(within(form).getByRole('radio', { name: /^Flaky test/ }))
    fireEvent.change(within(form).getByRole('textbox'), { target: { value: 'flips on CI' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Update status' }))
    await waitFor(() => expect(screen.queryByText('test pays')).toBeNull())
    expect(reportBar()).toHaveAttribute('role', 'status')
    expect(reportBar()).toHaveTextContent('"test pays" set to "Flaky test".')
    expect(statusOf('pays')).toBe('FLAKY_TEST')

    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Show triaged' }))
    expect(within(await row('test pays')).getByText('Flaky test')).toBeInTheDocument()

    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(sent()).toEqual([
      ['pays', { status: 'FLAKY_TEST', notes: 'flips on CI' }],
      ['pays', { status: 'PENDING_REVIEW', notes: null }],
    ]))
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" is back to "Pending review".'))
    expect(within(reportBar()).queryByRole('button', { name: 'Undo' })).toBeNull()
    fireEvent.click(screen.getByRole('radio', { name: 'Pending review' }))
    expect(await screen.findByText('test pays')).toBeInTheDocument()

    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Dismiss' }))
    expect(screen.queryByTestId('inbox-triage-report')).toBeNull()
  })

  it('an undo of a failure that was already triaged restores its status AND its notes', async () => {
    world[0] = failure('pays', { triage_status: 'WONT_FIX', triage_notes: 'old checkout' })
    open('/my-failures?view=triaged')
    fireEvent.click(within(await row('test pays')).getByRole('button', { name: 'Update status' }))
    const form = screen.getByRole('region', { name: 'Update triage status' })
    fireEvent.click(within(form).getByRole('radio', { name: /^Flaky test/ }))
    fireEvent.click(within(form).getByRole('button', { name: 'Update status' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" set to "Flaky test".'))
    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(sent().slice(-1)).toEqual([['pays', { status: 'WONT_FIX', notes: 'old checkout' }]]))
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" is back to "Won\'t fix".'))
  })

  it('an undo the server refuses says so and keeps the failure where it is', async () => {
    open()
    fireEvent.click(within(await row('test pays')).getByRole('button', { name: 'Update status' }))
    fireEvent.click(within(screen.getByRole('region', { name: 'Update triage status' })).getByRole('button', { name: 'Update status' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" set to "No action needed".'))
    service.updateTriageStatus.mockRejectedValueOnce(refused('Only the assignee or a QA lead can triage this failure'))
    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" could not be put back: Only the assignee or a QA lead can triage this failure'))
    expect(statusOf('pays')).toBe('REVIEWED_APPROVED')
  })
})

describe('Inbox: a bulk status change', () => {
  it('ticking a row does not open it; the header box ticks the page; the bar counts the ticked rows and never offers "Defect created"', async () => {
    open()
    await tick('test pays')
    expect(screen.getByTestId('where')).toHaveTextContent('/my-failures')
    expect(bulkBar()).toHaveTextContent('1 selected')
    const all = screen.getByRole('checkbox', { name: 'Select all failures on this page' }) as HTMLInputElement
    expect(all.checked).toBe(false)
    expect(all.indeterminate).toBe(true)
    fireEvent.click(all)
    expect(bulkBar()).toHaveTextContent('3 selected')
    expect(all.checked).toBe(true)
    expect(within(bulkBar()).getAllByRole('option').map((option) => option.textContent))
      .toEqual(['No action needed', 'Automation script issue', 'Flaky test', "Won't fix"])
    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Clear selection' }))
    expect(screen.queryByTestId('inbox-bulk-bar')).toBeNull()
    expect(sent()).toEqual([])
  })

  it('asks first with the number of rows; Cancel sends nothing; the answer sends one call per row and they leave the list', async () => {
    open()
    await tick('test pays')
    await tick('test ships')
    fireEvent.change(within(bulkBar()).getByRole('combobox', { name: 'Set status to' }), { target: { value: 'FLAKY_TEST' } })
    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Apply' }))
    // The first click only asks.
    expect(sent()).toEqual([])
    let question = screen.getByTestId('inbox-bulk-confirm')
    expect(question).toHaveTextContent('Set 2 failures to "Flaky test"? They leave this list; you can undo it afterwards.')
    fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByTestId('inbox-bulk-confirm')).toBeNull()
    expect(sent()).toEqual([])
    expect(bulkBar()).toHaveTextContent('2 selected')

    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Apply' }))
    question = screen.getByTestId('inbox-bulk-confirm')
    fireEvent.click(within(question).getByRole('button', { name: 'Update 2 failures' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('2 of 2 failures set to "Flaky test".'))
    expect(sent()).toEqual([['pays', { status: 'FLAKY_TEST', notes: null }], ['ships', { status: 'FLAKY_TEST', notes: null }]])
    await waitFor(() => expect(screen.queryByText('test pays')).toBeNull())
    expect(screen.queryByText('test ships')).toBeNull()
    expect(screen.getByText('test refunds')).toBeInTheDocument()
    expect(screen.queryByTestId('inbox-bulk-bar')).toBeNull()
    expect(screen.getByRole('tab', { name: /Team failures/ })).toHaveTextContent('1')

    // Undo puts both back, one call each.
    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('2 of 2 failures put back.'))
    expect(sent().slice(2)).toEqual([['pays', { status: 'PENDING_REVIEW', notes: null }], ['ships', { status: 'PENDING_REVIEW', notes: null }]])
    expect(await screen.findByText('test pays')).toBeInTheDocument()
  })

  it('says how many changed and how many were refused; the refused rows stay ticked and Undo covers only what changed', async () => {
    service.updateTriageStatus.mockImplementation(async (id, body) => {
      if (id === 'refunds') throw refused('Only the assignee or a QA lead can triage this failure')
      return triage(id, body)
    })
    open()
    await row('test pays')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all failures on this page' }))
    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Apply' }))
    fireEvent.click(within(screen.getByTestId('inbox-bulk-confirm')).getByRole('button', { name: 'Update 3 failures' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent(
      '2 of 3 failures set to "No action needed". 1 of 3 could not be changed: Only the assignee or a QA lead can triage this failure',
    ))
    expect(reportBar().querySelector('[data-report-failed]')).toHaveTextContent('1 of 3 could not be changed')
    await waitFor(() => expect(screen.queryByText('test pays')).toBeNull())
    expect(within(await row('test refunds')).getByRole('checkbox')).toBeChecked()
    expect(bulkBar()).toHaveTextContent('1 selected')

    service.updateTriageStatus.mockImplementation(triage)
    fireEvent.click(within(reportBar()).getByRole('button', { name: 'Undo' }))
    await waitFor(() => expect(reportBar()).toHaveTextContent('2 of 2 failures put back.'))
    expect(sent().slice(3).map(([id, body]) => [id, body.status])).toEqual([['pays', 'PENDING_REVIEW'], ['ships', 'PENDING_REVIEW']])
  })

  it('keeps at most four requests in flight', async () => {
    world = Array.from({ length: 9 }, (_, i) => failure(`f${i + 1}`))
    let inFlight = 0
    let most = 0
    service.updateTriageStatus.mockImplementation(async (id, body) => {
      inFlight += 1
      most = Math.max(most, inFlight)
      await new Promise((done) => setTimeout(done, 5))
      inFlight -= 1
      return triage(id, body)
    })
    open()
    await row('test f1')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all failures on this page' }))
    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Apply' }))
    const confirm = within(screen.getByTestId('inbox-bulk-confirm')).getByRole('button', { name: 'Update 9 failures' })
    fireEvent.click(confirm)
    // Both buttons are off while the rows are being sent: a second click cannot send them twice.
    expect(confirm).toBeDisabled()
    await waitFor(() => expect(reportBar()).toHaveTextContent('9 of 9 failures set to "No action needed".'))
    expect(sent()).toHaveLength(9)
    expect(most).toBe(4)
  })

  it('in the Triaged list a bulk change keeps each failure\'s notes, and can put failures back', async () => {
    world[0] = failure('pays', { triage_status: 'WONT_FIX', triage_notes: 'old checkout' })
    world[1] = failure('refunds', { triage_status: 'FLAKY_TEST' })
    open('/my-failures?view=triaged')
    await row('test pays')
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all failures on this page' }))
    expect(within(bulkBar()).getAllByRole('option').map((option) => option.textContent)[0]).toBe('Pending review')
    fireEvent.change(within(bulkBar()).getByRole('combobox', { name: 'Set status to' }), { target: { value: 'AUTOMATION_SCRIPT_ISSUE' } })
    fireEvent.click(within(bulkBar()).getByRole('button', { name: 'Apply' }))
    expect(screen.getByTestId('inbox-bulk-confirm')).toHaveTextContent('Set 2 failures to "Automation script issue"?')
    fireEvent.click(within(screen.getByTestId('inbox-bulk-confirm')).getByRole('button', { name: 'Update 2 failures' }))
    await waitFor(() => expect(sent()).toEqual([
      ['pays', { status: 'AUTOMATION_SCRIPT_ISSUE', notes: 'old checkout' }],
      ['refunds', { status: 'AUTOMATION_SCRIPT_ISSUE', notes: null }],
    ]))
  })
})

describe('Inbox: "Defect created" opens the defect form', () => {
  const chooseDefect = async () => {
    fireEvent.click(within(await row('test pays')).getByRole('button', { name: 'Update status' }))
    const form = screen.getByRole('region', { name: 'Update triage status' })
    fireEvent.click(within(form).getByRole('radio', { name: /^Defect created/ }))
    return form
  }

  it('with the failure filled in; creating the defect then sets the status with a note that names it', async () => {
    world[0] = failure('pays', { error_message: 'TimeoutError: gateway took 5012 ms', last_failure_step: 'Click "Pay"' })
    analytics.createDefect.mockResolvedValue({ id: 'd-123456789', project_id: 'project-1', title: 'test pays: TimeoutError: gateway took 5012 ms', severity: 'P1', resolution_status: 'OPEN', created_at: '2026-10-05T12:00:00Z' })
    open()
    const form = await chooseDefect()
    fireEvent.change(within(form).getByRole('textbox'), { target: { value: 'seen twice' } })
    expect(within(form).queryByRole('button', { name: 'Update status' })).toBeNull()
    fireEvent.click(within(form).getByRole('button', { name: 'Open defect form' }))
    // Opening the form sends nothing.
    expect(sent()).toEqual([])

    const defect = await screen.findByRole('region', { name: 'New defect' })
    expect(defect.closest('tr')).toHaveAttribute('data-in-page-row')
    expect(defect.closest('tr')?.previousElementSibling).toBe(await row('test pays'))
    expect(within(defect).getByLabelText(/^Title/)).toHaveValue('test pays: TimeoutError: gateway took 5012 ms')
    expect(within(defect).getByLabelText(/^Test name/)).toHaveValue('test pays')
    expect(within(defect).getByLabelText(/^Suite name/)).toHaveValue('Checkout')
    expect((within(defect).getByLabelText(/^Description/) as HTMLTextAreaElement).value).toContain('Failed at: Click "Pay"')
    expect((within(defect).getByLabelText(/^Description/) as HTMLTextAreaElement).value).toContain('/runs/run-1/tests/pays')

    fireEvent.click(within(defect).getByRole('button', { name: 'Create defect' }))
    await waitFor(() => expect(sent()).toEqual([
      ['pays', { status: 'DEFECT_CREATED', notes: 'Defect d-123456: test pays: TimeoutError: gateway took 5012 ms\nseen twice' }],
    ]))
    expect(analytics.createDefect).toHaveBeenCalledWith(expect.objectContaining({
      project_id: 'project-1', title: 'test pays: TimeoutError: gateway took 5012 ms', test_name: 'test pays', suite_name: 'Checkout',
    }))
    await waitFor(() => expect(screen.queryByText('test pays')).toBeNull())
    expect(reportBar()).toHaveTextContent('"test pays" set to "Defect created". Undo puts the status back; the defect stays on the Defects page.')
    expect(screen.queryByRole('region', { name: 'New defect' })).toBeNull()
  })

  it('"Set status only" is for a defect logged elsewhere: the status and the notes, no defect', async () => {
    open()
    const form = await chooseDefect()
    fireEvent.change(within(form).getByRole('textbox'), { target: { value: ' https://jira.example.test/browse/SHOP-77 ' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Set status only' }))
    await waitFor(() => expect(sent()).toEqual([['pays', { status: 'DEFECT_CREATED', notes: 'https://jira.example.test/browse/SHOP-77' }]]))
    expect(analytics.createDefect).not.toHaveBeenCalled()
    await waitFor(() => expect(reportBar()).toHaveTextContent('"test pays" set to "Defect created".'))
    expect(reportBar()).not.toHaveTextContent('the defect stays')
  })

  it('a defect that was created but a status that was refused: it says both, and the failure stays to triage', async () => {
    analytics.createDefect.mockResolvedValue({ id: 'd-123456789', project_id: 'project-1', title: 'test pays fails', severity: 'P1', resolution_status: 'OPEN', created_at: '2026-10-05T12:00:00Z' })
    service.updateTriageStatus.mockRejectedValueOnce(refused('Only the assignee or a QA lead can triage this failure'))
    open()
    const form = await chooseDefect()
    fireEvent.click(within(form).getByRole('button', { name: 'Open defect form' }))
    const defect = await screen.findByRole('region', { name: 'New defect' })
    fireEvent.click(within(defect).getByRole('button', { name: 'Create defect' }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(
      "The defect was created, but the failure's status was not changed: Only the assignee or a QA lead can triage this failure",
    ))
    expect(screen.queryByTestId('inbox-triage-report')).toBeNull()
    expect(screen.getByText('test pays')).toBeInTheDocument()
  })

  it('Cancel in the defect form creates nothing and changes nothing', async () => {
    open()
    const form = await chooseDefect()
    fireEvent.click(within(form).getByRole('button', { name: 'Open defect form' }))
    const defect = await screen.findByRole('region', { name: 'New defect' })
    fireEvent.click(within(defect).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'New defect' })).toBeNull())
    expect(analytics.createDefect).not.toHaveBeenCalled()
    expect(sent()).toEqual([])
  })
})
