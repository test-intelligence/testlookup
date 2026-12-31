/**
 * Subscribing to a digest, pausing and ending it, deleting a view, and the
 * preview: what each kind of digest sends, and what a refusal leaves on
 * screen. The real hooks read a small in-memory server, so a change shows only
 * when the page reads again.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { refreshFeatureFlags } from '@/hooks/useFeatureFlags'
import * as digests from '@/services/digestService'
import { featureFlagService } from '@/services/featureFlagService'
import { deleteSavedView, listSavedViews } from '@/services/savedViewsService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import DigestsPage from './DigestsPage'

vi.mock('@/services/digestService', async (original) => ({
  ...(await original<object>()), listSubscriptions: vi.fn(), createSubscription: vi.fn(), updateSubscription: vi.fn(),
  pauseSubscription: vi.fn(), resumeSubscription: vi.fn(), deleteSubscription: vi.fn(), previewDigest: vi.fn(),
}))
vi.mock('@/services/savedViewsService', () => ({ listSavedViews: vi.fn(), createSavedView: vi.fn(), updateSavedView: vi.fn(), deleteSavedView: vi.fn() }))
vi.mock('@/services/releasesService', () => ({ releasesService: { list: async () => ({ items: [], total: 0 }) } }))
vi.mock('@/services/featureFlagService', () => ({ featureFlagService: { status: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(digests)
const initialProject = useProjectStore.getState()
const refused = new Error('no')
/** What the server holds. */
let subs: Record<string, unknown>[]
let views: Record<string, unknown>[]
let retro: boolean
const change = (id: string, more: object) => { subs = subs.map((s) => (s.id === id ? { ...s, ...more } : s)) }

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'u1', role: 'QA_LEAD' } as never })
  useProjectStore.setState({ activeProjectId: 'p1' })
  subs = [{ id: 's1', name: 'Monday summary', schedule: 'WEEKLY', channel: 'email', is_active: true, is_paused: false, delivery_count: 2 }]
  views = [{ id: 'v1', project_id: 'p1', name: 'Checkout only', page: 'trends', filters: { kind: 'report_view', suites: ['checkout'] }, is_shared: false, is_default: false }]
  retro = false
  service.listSubscriptions.mockImplementation(async () => subs as never)
  service.createSubscription.mockImplementation(async (made) => { subs = [...subs, { id: `s${subs.length + 1}`, is_active: true, delivery_count: 0, ...made }]; return {} as never })
  service.pauseSubscription.mockImplementation(async (id) => { change(id, { is_paused: true }); return {} as never })
  service.resumeSubscription.mockImplementation(async (id) => { change(id, { is_paused: false }); return {} as never })
  service.deleteSubscription.mockImplementation(async (id) => { subs = subs.filter((s) => s.id !== id) })
  vi.mocked(listSavedViews).mockImplementation(async () => views as never)
  vi.mocked(deleteSavedView).mockImplementation(async (id) => { views = views.filter((v) => v.id !== id) })
  vi.mocked(featureFlagService.status).mockImplementation(async (key) => ({ key, enabled: retro }))
})
afterEach(() => {
  useProjectStore.setState(initialProject)
  useAuthStore.setState({ user: null })
  resetAppMutate()
})

const show = async (ready: string | RegExp = 'Monday summary', tab = 'subscriptions') => {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><SwrMutateBridge />
      <MemoryRouter initialEntries={[`/settings/digests?tab=${tab}`]}><DigestsPage /></MemoryRouter></SWRConfig>,
  )
  await screen.findByText(ready)
}
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))
const set = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const row = (id: string) => document.querySelector(`[data-subscription-row="${id}"]`) as HTMLElement

describe('subscribing', () => {
  it.each([
    ['a Per Run digest: which runs it is about', { Schedule: 'PER_RUN', Channel: 'slack', Trigger: 'failed_only' },
      { schedule: 'PER_RUN', channel: 'slack', trigger_filter: 'failed_only' }, 'Per Run via slack · failed only'],
    ['a Per Suite digest: its suite', { Schedule: 'PER_SUITE', 'Suite Name': ' smoke-tests ' },
      { schedule: 'PER_SUITE', channel: 'email', scope_type: 'suite', scope_value: 'smoke-tests' }, 'Per Suite · smoke-tests via email'],
    ['a Daily one by email: whether the report comes with it', { Schedule: 'DAILY' },
      { schedule: 'DAILY', channel: 'email', report_attachment: true }, 'Daily via email · Report attached'],
    ['a Daily one on Teams: no report', { Channel: 'teams', Schedule: 'DAILY' }, { schedule: 'DAILY', channel: 'teams' }, 'Daily via teams'],
  ])('sends %s', async (_what, choices, sent, listed) => {
    await show()
    // Ticked while the form still offers it, then the digest is chosen.
    fireEvent.click(screen.getByRole('checkbox', { name: /Attach analysis report/ }))
    set('Digest Name', ' Mine ')
    for (const [label, value] of Object.entries(choices)) set(label, value)
    click('Subscribe')
    await screen.findByText('Mine')
    expect(service.createSubscription).toHaveBeenCalledWith({ project_id: 'p1', name: 'Mine', ...sent })
    expect(row('s2')).toHaveTextContent(listed)
    expect(toast.success).toHaveBeenCalledWith('Subscription created')
    expect(screen.getByLabelText('Digest Name')).toHaveValue('')
  })

  it('under All projects names no project', async () => {
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    await show()
    set('Digest Name', 'Everything')
    click('Subscribe')
    await waitFor(() => expect(service.createSubscription).toHaveBeenCalledWith(expect.objectContaining({ project_id: null, name: 'Everything' })))
  })

  it('needs a name', async () => {
    await show()
    set('Digest Name', '  ')
    click('Subscribe')
    expect(toast.error).toHaveBeenCalledWith('Name is required')
    expect(service.createSubscription).not.toHaveBeenCalled()
  })

  it('falls back to Weekly when Weekly Retro is switched off while it is chosen', async () => {
    retro = true
    await show()
    await screen.findByRole('option', { name: 'Weekly Retro' })
    set('Schedule', 'WEEKLY_RETRO')
    set('Digest Name', 'Review')
    retro = false
    await act(async () => { await refreshFeatureFlags() })
    await waitFor(() => expect(screen.getByLabelText('Schedule')).toHaveDisplayValue('Weekly'))
    click('Subscribe')
    await waitFor(() => expect(service.createSubscription).toHaveBeenCalledWith(expect.objectContaining({ schedule: 'WEEKLY' })))
  })

  // The server keeps no name unique: two subscriptions would deliver every digest twice.
  it('twice in a row (a double-click) makes one subscription', async () => {
    await show()
    set('Digest Name', 'Mine')
    click('Subscribe')
    click('Subscribe')
    await screen.findAllByText('Mine')
    expect(service.createSubscription).toHaveBeenCalledTimes(1)
  })

  it('that is refused can be sent again', async () => {
    service.createSubscription.mockRejectedValueOnce(refused)
    await show()
    set('Digest Name', 'Mine')
    click('Subscribe')
    expect(await screen.findByText('Failed to create subscription')).toBeInTheDocument()
    click('Subscribe')
    expect(await screen.findByText('Mine')).toBeInTheDocument()
  })
})

describe('a subscription', () => {
  it('reads Paused once paused and Active once resumed', async () => {
    await show()
    click('Pause')
    expect(await within(row('s1')).findByText('Paused')).toBeInTheDocument()
    click('Resume')
    expect(await within(row('s1')).findByText('Active')).toBeInTheDocument()
    expect(service.resumeSubscription).toHaveBeenCalledWith('s1')
  })

  it.each([
    ['pause', false, () => { service.pauseSubscription.mockRejectedValue(refused); click('Pause') }, 'Active'],
    ['resume', true, () => { service.resumeSubscription.mockRejectedValue(refused); click('Resume') }, 'Paused'],
    ['unsubscribe', false, () => {
      service.deleteSubscription.mockRejectedValue(refused)
      click('Unsubscribe')
      fireEvent.click(document.querySelector('[data-inline-confirm-action]') as HTMLElement)
    }, 'Active'],
  ])('stays as it was when %s is refused', async (_what, paused, press, state) => {
    change('s1', { is_paused: paused })
    await show()
    press()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed'))
    expect(within(row('s1')).getByText(state)).toBeInTheDocument()
    expect(toast.success).not.toHaveBeenCalled()
  })

  it.each([
    ['subscriptions', service.listSubscriptions, /^No digest subscriptions/, 'Monday summary'],
    ['saved-views', vi.mocked(listSavedViews), /^No saved views/, 'Checkout only'],
  ])('a list (%s) that cannot be read is said to have failed, not to be empty; Retry reads it', async (tab, read, empty, first) => {
    read.mockRejectedValueOnce(refused)
    await show('Could not load data', tab)
    expect(screen.queryByText(empty)).not.toBeInTheDocument()
    click('Retry')
    expect(await screen.findByText(first)).toBeInTheDocument()
    expect(screen.queryByText('Could not load data')).not.toBeInTheDocument()
  })
})

describe('saved views', () => {
  it('a view leaves the list once deleted, and stays when that is refused', async () => {
    vi.mocked(deleteSavedView).mockRejectedValueOnce(refused)
    await show('Checkout only', 'saved-views')
    const remove = () => { click('Delete'); fireEvent.click(document.querySelector('[data-inline-confirm-action]') as HTMLElement) }
    remove()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed'))
    expect(screen.getByText('Checkout only')).toBeInTheDocument()
    remove()
    expect(await screen.findByText('No saved views.')).toBeInTheDocument()
    expect(deleteSavedView).toHaveBeenLastCalledWith('v1')
  })

  it.each([['New view', 'New view'], ['Edit', 'Edit view Checkout only']])('%s: Cancel closes the editor and the view stays', async (open, editor) => {
    await show('Checkout only', 'saved-views')
    click(open)
    expect(screen.getByRole('region', { name: editor })).toBeInTheDocument()
    click('Cancel')
    expect(screen.queryByRole('region', { name: editor })).not.toBeInTheDocument()
    expect(screen.getByText('Checkout only')).toBeInTheDocument()
  })

  it('that cannot be read are asked for again with Retry', async () => {
    vi.mocked(listSavedViews).mockRejectedValueOnce(refused)
    await show()
    click('Choose a saved view')
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('option', { name: 'Checkout only' })).toBeInTheDocument()
  })
})

describe('the preview', () => {
  const PREVIEW = {
    project_name: 'Checkout', period: 'daily', total_runs: 12, avg_pass_rate: 91.26, pass_rate_trend: -2.5, new_regressions: 3, flaky_test_count: 4,
    action_items: ['Fix the payment timeout'], top_blockers: ['Login is down'], top_clusters: [], release_decisions: [],
  }
  it('is asked for the period chosen, and shows the numbers, what to do and what blocks', async () => {
    service.previewDigest.mockResolvedValue(PREVIEW as never)
    await show('Generate Preview', 'preview')
    set('Period', 'daily')
    click('Generate Preview')
    const sheet = (await screen.findByRole('heading', { name: 'Daily Digest — Checkout' })).parentElement as HTMLElement
    expect(service.previewDigest).toHaveBeenCalledWith('p1', 'daily')
    for (const text of ['91.3%', '(-2.5%)', '→ Fix the payment timeout', '• Login is down']) expect(sheet).toHaveTextContent(text)
    expect(sheet).toHaveTextContent('12Runs3Regressions4Flaky Tests')
  })

  it('that fails says so, and can be asked for again', async () => {
    service.previewDigest.mockRejectedValueOnce(refused).mockResolvedValue({ ...PREVIEW, project_name: null, period: 'weekly', pass_rate_trend: 1 } as never)
    await show('Generate Preview', 'preview')
    click('Generate Preview')
    expect(screen.getByRole('button', { name: 'Generating...' })).toBeDisabled()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Preview failed'))
    click('Generate Preview')
    expect(await screen.findByRole('heading', { name: 'Weekly Digest — All Projects' })).toBeInTheDocument()
    expect(screen.getByText('(+1.0%)')).toBeInTheDocument()
  })
})
