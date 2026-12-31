/**
 * Inbox › assigned failures: what Update status and Reassign send, what
 * happens to the row afterwards, and what is said when they are refused; the
 * pager and the Age column (`MyFailuresPage.inbox.test.tsx` covers where the
 * forms open). Real stores, hooks and shared cache; only the service is stubbed.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { myFailuresService } from '@/services/myFailuresService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { useTimeWindowStore } from '@/store/timeWindowStore'
import type { MyFailureItem } from '@/types/myFailures'
import { appMutate } from '@/utils/swrCacheMutate'
import MyFailuresPage from './MyFailuresPage'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/services/myFailuresService', () => ({
  myFailuresService: { list: vi.fn(), count: vi.fn(), getReassignOptions: vi.fn(), reassign: vi.fn(), updateTriageStatus: vi.fn() },
}))
// The Approvals tab and its count have their own tests and their own reads.
vi.mock('@/hooks/useMyExecutions', () => ({ useMyExecutions: () => ({ data: undefined }) }))
vi.mock('./inbox/ApprovalsTab', () => ({ default: () => null, ApprovalsCountBadge: () => null }))
const service = vi.mocked(myFailuresService)

const failure = (id: string, over: Partial<MyFailureItem> = {}): MyFailureItem => ({
  id, test_name: `test ${id}`, suite_name: 'Checkout', status: 'FAILED', created_at: '2026-10-05T12:00:00Z', test_run_id: 'run-1',
  project_id: 'project-1', navigation_url: `/runs/run-1/tests/${id}`, ...over,
})
const person = (user_id: string, full_name: string | null) => ({ user_id, full_name, username: user_id, email: `${user_id}@example.test` })
const refused = (detail?: string) => ({ response: { status: 409, data: { detail } } })
/** The unresolved failures of each project; the two reads answer from it. */
let inbox: Record<string, MyFailureItem[]>
const resolve = (id: string) => { inbox['project-1'] = inbox['project-1'].filter((f) => f.id !== id) }

function Where() { return <output data-testid="where">{useLocation().pathname}</output> }
function open(role = 'QA_LEAD') {
  act(() => useAuthStore.setState({ user: { id: 'me', role } as never }))
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <SwrMutateBridge />
      <MemoryRouter initialEntries={['/my-failures']}><Where /><MyFailuresPage /></MemoryRouter>
    </SWRConfig>,
  )
}
const chooseProject = (id: string, name: string) => act(() => useProjectStore.setState({ activeProjectId: id, activeProject: { id, name } as never }))
const row = async (name: string) => (await screen.findByText(name)).closest('tr') as HTMLTableRowElement
const press = async (name: string, button: string) => fireEvent.click(within(await row(name)).getByRole('button', { name: button }))
const form = () => screen.getByRole('region', { name: /triage status|Reassign failure/ })
const formGone = () => waitFor(() => expect(screen.queryByRole('region', { name: /triage status|Reassign failure/ })).toBeNull())
const inForm = (name: string | RegExp) => within(form()).getByRole('button', { name })
const pick = (name: RegExp) => fireEvent.click(within(form()).getByRole('radio', { name }))
const pages = () => service.list.mock.calls.map(([asked]) => [asked.project_id, asked.scope, asked.page])

beforeEach(() => {
  vi.resetAllMocks()
  useTimeWindowStore.setState({ days: 7 })
  chooseProject('project-1', 'Web Shop')
  inbox = { 'project-1': [failure('pays'), failure('refunds')] }
  service.list.mockImplementation(async ({ project_id, page = 1, size = 25 }) => {
    const all = inbox[project_id ?? ''] ?? []
    return { items: all.slice((page - 1) * size, page * size), total: all.length, page, size, pages: Math.ceil(all.length / size), unresolved_total: all.length }
  })
  service.count.mockImplementation(async () => ({ count: inbox['project-1'].length }))
  service.getReassignOptions.mockResolvedValue({
    project_id: 'project-1', suite_name: 'Checkout', suite_owner: person('dana', 'Dana Whitfield'), qa_engineers: [person('priya', 'Priya Nair'), person('sam', null)],
  })
})
afterEach(() => {
  vi.useRealTimers()
  act(() => {
    useAuthStore.setState({ user: null })
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
  })
})

describe('Inbox: Update status', () => {
  it('sends the chosen status and the trimmed notes for that failure; the row leaves the list and the counts', async () => {
    let answer: () => void = () => undefined
    service.updateTriageStatus.mockReturnValueOnce(new Promise((done) => { answer = () => { resolve('refunds'); done(failure('refunds')) } }))
    open('TESTER')
    expect(await screen.findByText('assigned')).toHaveTextContent('2 assigned')
    await press('test refunds', 'Update status')
    // Issue 994: "Defect created" now continues to the defect form (`MyFailuresPage.triage.test.tsx`),
    // so the status sent straight from this form is another one; and what changed is said in the bar
    // above the table, which carries Undo, in place of a toast.
    pick(/^Won't fix/)
    fireEvent.change(within(form()).getByRole('textbox'), { target: { value: '  SHOP-12  ' } })
    fireEvent.click(inForm('Update status'))
    expect(inForm('Saving…')).toBeDisabled()
    await act(async () => answer())

    expect(service.updateTriageStatus.mock.calls).toEqual([['refunds', { status: 'WONT_FIX', notes: 'SHOP-12' }]])
    expect(screen.getByTestId('inbox-triage-report')).toHaveTextContent('"test refunds" set to "Won\'t fix".')
    await formGone()
    await waitFor(() => expect(screen.queryByText('test refunds')).toBeNull())
    expect(screen.getByText('test pays')).toBeInTheDocument()
    expect(screen.getByText('assigned')).toHaveTextContent('1 assigned')
    // The number of the sidebar badge, which spans every project, is read again too.
    await waitFor(() => expect(service.count).toHaveBeenCalledTimes(2))
    expect(screen.getByTestId('where')).toHaveTextContent('/my-failures')
  })

  // Issue 994: the first choice is named "No action needed" (it was "Reviewed & approved"); the value sent is the same.
  it('starts on "No action needed" with no notes, and offers no way back to pending', async () => {
    service.updateTriageStatus.mockResolvedValue(failure('pays'))
    open()
    await press('test pays', 'Update status')
    expect(within(form()).getAllByRole('radio').map((r) => (r as HTMLInputElement).checked)).toEqual([true, false, false, false, false])
    expect(within(form()).getByRole('radio', { name: /^No action needed/ })).toBeChecked()
    expect(within(form()).queryByText(/Reviewed & approved/)).toBeNull()
    expect(within(form()).queryByRole('radio', { name: /pending/i })).toBeNull()
    fireEvent.change(within(form()).getByRole('textbox'), { target: { value: '   ' } })
    fireEvent.click(inForm('Update status'))
    await waitFor(() => expect(service.updateTriageStatus.mock.calls).toEqual([['pays', { status: 'REVIEWED_APPROVED', notes: null }]]))
    await formGone()
  })

  it('keeps notes to the 2000 characters the server takes', async () => {
    open()
    await press('test pays', 'Update status')
    fireEvent.change(within(form()).getByRole('textbox'), { target: { value: 'x'.repeat(2001) } })
    expect(within(form()).getByRole('textbox')).toHaveValue('x'.repeat(2000))
  })

  it.each([
    { detail: 'Only the assignee or a QA lead can triage this failure', says: 'Only the assignee or a QA lead can triage this failure' },
    { detail: undefined, says: 'Failed to update status' },
  ])('a refusal says "$says" and keeps the row, the choice and the notes', async ({ detail, says }) => {
    service.updateTriageStatus.mockRejectedValueOnce(refused(detail))
    open()
    await press('test pays', 'Update status')
    pick(/^Won't fix/)
    fireEvent.change(within(form()).getByRole('textbox'), { target: { value: 'Old checkout' } })
    fireEvent.click(inForm('Update status'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    expect(toast.success).not.toHaveBeenCalled()
    await waitFor(() => expect(inForm('Update status')).toBeEnabled())
    expect(within(form()).getByRole('radio', { name: /^Won't fix/ })).toBeChecked()
    expect(within(form()).getByRole('textbox')).toHaveValue('Old checkout')
    expect(service.list).toHaveBeenCalledTimes(1)
  })

  it('Cancel sends nothing', async () => {
    open()
    await press('test pays', 'Update status')
    pick(/^Flaky test/)
    fireEvent.click(inForm('Cancel'))
    await formGone()
    expect(service.updateTriageStatus).not.toHaveBeenCalled()
  })
})

describe('Inbox: Reassign', () => {
  it('goes to the suite owner unless someone else is picked; the row leaves', async () => {
    service.reassign.mockImplementationOnce(async (id) => { resolve(id); return failure(id) })
    open()
    await press('test refunds', 'Reassign')
    expect(await within(form()).findByRole('radio', { name: /Dana Whitfield/ })).toBeChecked()
    // Someone without a full name is still named.
    expect(within(form()).getAllByRole('radio').map((r) => r.closest('label')?.textContent)).toEqual([
      'Dana Whitfielddana@example.testSuite owner', 'Priya Nairpriya@example.testQA Engineer', 'samsam@example.testQA Engineer',
    ])
    pick(/Priya Nair/)
    fireEvent.click(inForm('Reassign'))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Failure reassigned'))
    expect(service.reassign.mock.calls).toEqual([['refunds', 'priya']])
    await formGone()
    await waitFor(() => expect(screen.queryByText('test refunds')).toBeNull())
  })

  it('without a choice the suite owner is sent, and the button is busy meanwhile', async () => {
    let answer: () => void = () => undefined
    service.reassign.mockReturnValueOnce(new Promise((done) => { answer = () => done(failure('pays')) }))
    open()
    await press('test pays', 'Reassign')
    await within(form()).findByRole('radio', { name: /Dana Whitfield/ })
    pick(/Priya Nair/)
    pick(/Dana Whitfield/)
    fireEvent.click(inForm('Reassign'))
    expect(inForm('Reassigning…')).toBeDisabled()
    await act(async () => answer())
    expect(service.reassign.mock.calls).toEqual([['pays', 'dana']])
    await formGone()
  })

  it('a suite with no owner offers the first QA engineer', async () => {
    service.getReassignOptions.mockResolvedValue({ project_id: 'project-1', suite_name: null, suite_owner: null, qa_engineers: [person('priya', 'Priya Nair')] })
    service.reassign.mockResolvedValue(failure('pays'))
    open()
    await press('test pays', 'Reassign')
    expect(await within(form()).findByRole('radio', { name: /Priya Nair/ })).toBeChecked()
    fireEvent.click(inForm('Reassign'))
    await waitFor(() => expect(service.reassign.mock.calls).toEqual([['pays', 'priya']]))
    await formGone()
  })

  it('Cancel gives it to nobody', async () => {
    open()
    await press('test pays', 'Reassign')
    await within(form()).findByRole('radio', { name: /Priya Nair/ })
    pick(/Priya Nair/)
    fireEvent.click(inForm('Cancel'))
    await formGone()
    expect(service.reassign).not.toHaveBeenCalled()
  })

  it('nobody to give it to: it says where to add one and offers no Reassign', async () => {
    service.getReassignOptions.mockResolvedValue({ project_id: 'project-1', suite_name: null, suite_owner: null, qa_engineers: [] })
    open()
    await press('test pays', 'Reassign')
    expect(await within(form()).findByText(/this project has no QA Engineer members/)).toBeInTheDocument()
    expect(within(form()).queryByRole('button', { name: 'Reassign' })).toBeNull()
  })

  it.each([
    { detail: 'QA_LEAD is required on this project', says: 'QA_LEAD is required on this project' },
    { detail: undefined, says: 'Could not load reassignment options.' },
  ])('people that could not be read: "$says", not an empty list', async ({ detail, says }) => {
    service.getReassignOptions.mockRejectedValue(refused(detail))
    open()
    await press('test pays', 'Reassign')
    expect(await within(form()).findByText(says)).toBeInTheDocument()
    expect(within(form()).queryByText(/no QA Engineer members/)).toBeNull()
    expect(within(form()).queryByRole('button', { name: 'Reassign' })).toBeNull()
  })

  it.each([
    { detail: 'Priya is no longer a member', says: 'Priya is no longer a member' },
    { detail: undefined, says: 'Failed to reassign' },
  ])('a refusal says "$says" and keeps the row and the choice', async ({ detail, says }) => {
    service.reassign.mockRejectedValueOnce(refused(detail))
    open()
    await press('test pays', 'Reassign')
    await within(form()).findByRole('radio', { name: /Priya Nair/ })
    pick(/Priya Nair/)
    fireEvent.click(inForm('Reassign'))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(says))
    await waitFor(() => expect(inForm('Reassign')).toBeEnabled())
    expect(within(form()).getByRole('radio', { name: /Priya Nair/ })).toBeChecked()
    expect(service.list).toHaveBeenCalledTimes(1)
  })
})

describe('Inbox: a list with nothing in it', () => {
  it('that could not be read says so, never "caught up"', async () => {
    service.list.mockRejectedValue(refused())
    open()
    expect(await screen.findByText(/load your failures\. The inbox will retry automatically\./)).toBeInTheDocument()
    expect(screen.queryByText(/caught up|No open team failures/)).toBeNull()
  })

  it.each([
    { role: 'QA_LEAD', days: 1, says: 'No unresolved failures across Web Shop in the last 24 hours.' },
    { role: 'TESTER', days: 7, says: 'No failed or broken tests assigned to you in the last 7 days.' },
  ])('of a $role over $days day(s) says "$says"', async ({ role, days, says }) => {
    act(() => useTimeWindowStore.setState({ days }))
    inbox['project-1'] = []
    open(role)
    expect(await screen.findByText((text) => text.startsWith(says))).toBeInTheDocument()
    expect(service.list.mock.lastCall?.[0]).toMatchObject({ project_id: 'project-1', days, scope: role === 'TESTER' ? 'mine' : 'team' })
  })
})

describe('Inbox: the pager', () => {
  const many = (n: number, prefix = 'f') => Array.from({ length: n }, (_, i) => failure(`${prefix}${i + 1}`))
  const next = () => fireEvent.click(screen.getByRole('button', { name: 'Next page' }))

  it('asks for the next page, and starts again at the first when whose failures or the window changes', async () => {
    inbox['project-1'] = many(26)
    open()
    await row('test f1')
    next()
    expect(await screen.findByText('test f26')).toBeInTheDocument()
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'mine' }))
    await row('test f1')
    next()
    await row('test f26')
    act(() => useTimeWindowStore.setState({ days: 30 }))
    await row('test f1')
    expect(pages()).toEqual([
      ['project-1', 'team', 1], ['project-1', 'team', 2], ['project-1', 'mine', 1], ['project-1', 'mine', 2], ['project-1', 'mine', 1],
    ])
  })

  it('another project starts at its first page', async () => {
    inbox['project-1'] = many(26)
    inbox['project-2'] = [failure('other')]
    open()
    await row('test f1')
    next()
    await row('test f26')
    chooseProject('project-2', 'Search')
    await waitFor(() => expect(service.list.mock.lastCall?.[0].project_id).toBe('project-2'))
    await waitFor(() => expect(screen.queryByText('No open team failures')).toBeNull(), { timeout: 1000 })
    expect(screen.getByText('test other')).toBeInTheDocument()
    expect(pages().filter(([project]) => project === 'project-2')).toEqual([['project-2', 'team', 1]])
  })

  it('resolving the last failure of the last page goes back to the ones that are left', async () => {
    inbox['project-1'] = many(26)
    service.updateTriageStatus.mockImplementationOnce(async (id) => { resolve(id); return failure(id) })
    open()
    await row('test f1')
    next()
    await press('test f26', 'Update status')
    fireEvent.click(inForm('Update status'))
    await waitFor(() => expect(screen.queryByText('test f26')).toBeNull())
    await waitFor(() => expect(screen.getByText('test f1')).toBeInTheDocument(), { timeout: 1000 })
    expect(pages().slice(-1)).toEqual([['project-1', 'team', 1]])

    // A new failure fills a second page again: Next opens it at the first click.
    inbox['project-1'].push(failure('late'))
    await act(async () => { await appMutate((key: unknown) => Array.isArray(key) && key[0] === 'my-failures') })
    await screen.findByText('Page 1 of 2')
    next()
    expect(await screen.findByText('test late')).toBeInTheDocument()
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
  })
})

describe('Inbox: Age', () => {
  it('says how long ago in the largest whole unit, and nothing for a time that is not in the past', async () => {
    vi.useFakeTimers({ now: new Date('2026-10-05T12:00:00Z'), toFake: ['Date'] })
    const ago = (seconds: number) => new Date(Date.now() - seconds * 1000).toISOString()
    const times: Record<string, [string, string]> = {
      seconds: [ago(59), 'just now'], minute: [ago(60), '1m ago'], hour: [ago(3599), '59m ago'], hours: [ago(3600), '1h ago'],
      almost: [ago(86_399), '23h ago'], day: [ago(86_400), '1d ago'], days: [ago(3 * 86_400 - 1), '2d ago'], ahead: [ago(-5), '—'], broken: ['not a date', '—'],
    }
    inbox['project-1'] = Object.entries(times).map(([id, [created_at]]) => failure(id, { created_at }))
    open()
    for (const [id, [, age]] of Object.entries(times)) expect((await row(`test ${id}`)).cells[5], id).toHaveTextContent(age)
  })
})
