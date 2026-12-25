/**
 * A person's own notification channels: what Save, Remove and Send test send,
 * what the card says once the page has read again, and the history list. The
 * real hooks run over a small in-memory server, with polling off.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { notificationService } from '@/services/notificationService'
import { useAuthStore } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import MyNotificationsPage from './MyNotificationsPage'

vi.mock('@/config/refreshIntervals', () => ({ REFRESH_INTERVALS: { REALTIME: 0, ACTIVE: 0, POLLING: 0, BACKGROUND: 0 } }))
vi.mock('@/services/notificationService', () => ({
  notificationService: {
    listPreferences: vi.fn(), upsertPreference: vi.fn(), updatePreference: vi.fn(), deletePreference: vi.fn(), sendTest: vi.fn(),
    listHistory: vi.fn(), markRead: vi.fn(), markAllRead: vi.fn(),
  },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(notificationService)
const initialAuth = useAuthStore.getState()
const initialProject = useProjectStore.getState()
const refused = new Error('no')
/** What the server holds: a webhook is stored, and only its host is given back. */
let prefs: Record<string, unknown>[]
let logs: Record<string, unknown>[]
const keep = (sent: Record<string, unknown>) => {
  const { slack_webhook_url: url, ...rest } = sent
  return { ...rest, ...(url == null ? {} : { slack_webhook_set: url !== '', slack_webhook_host: url ? new URL(String(url)).host : null }) }
}

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'VIEWER', email: 'me@example.com' } as never })
  useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
  prefs = [{ id: 'mail', channel: 'email', project_id: null, enabled: true, events: ['run_failed'], failure_rate_threshold: 80, email_override: 'old@example.com' }]
  logs = [
    { id: 'n1', channel: 'email', event_type: 'run_failed', title: 'Build 42 failed', status: 'sent', is_read: false, created_at: '2026-03-02T10:00:00Z' },
    { id: 'n2', channel: 'slack', event_type: 'high_failure_rate', title: 'Build 41 is mostly red', status: 'failed', is_read: false, created_at: '2026-03-01T10:00:00Z' },
  ]
  service.listPreferences.mockImplementation(async () => prefs as never)
  service.upsertPreference.mockImplementation(async (sent) => { prefs = [...prefs, { id: sent.channel, ...keep(sent as never) }]; return {} as never })
  service.updatePreference.mockImplementation(async (id, sent) => { prefs = prefs.map((p) => (p.id === id ? { ...p, ...keep(sent as never) } : p)); return {} as never })
  service.deletePreference.mockImplementation(async (id) => { prefs = prefs.filter((p) => p.id !== id) })
  service.listHistory.mockImplementation(async () => logs as never)
  service.markRead.mockImplementation(async (id) => { logs = logs.map((l) => (l.id === id ? { ...l, is_read: true } : l)); return undefined as never })
  service.markAllRead.mockImplementation(async () => { logs = logs.map((l) => ({ ...l, is_read: true })); return undefined as never })
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  useProjectStore.setState(initialProject)
  resetAppMutate()
})

const card = (channel: string) => within(document.querySelector(`[data-channel-card="${channel}"]`) as HTMLElement)
const click = (name: string | RegExp, scope: Pick<typeof screen, 'getByRole'> = screen) => fireEvent.click(scope.getByRole('button', { name }))
const show = async () => {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><SwrMutateBridge />
      <MemoryRouter><MyNotificationsPage /></MemoryRouter></SWRConfig>,
  )
  await screen.findByText('Notify me when')
}
/** Open Slack, which this person has not set up. */
const openSlack = async () => { await show(); click(/^Slack/) ; return card('slack') }
const type = (scope: ReturnType<typeof card>, label: string | RegExp, value: string) => fireEvent.change(scope.getByLabelText(label), { target: { value } })

describe('a channel', () => {
  it('set up for the first time sends the choices made, and then reads Active', async () => {
    const slack = await openSlack()
    expect(slack.getByText('Not configured')).toBeInTheDocument()
    expect(slack.queryByRole('button', { name: 'Send test' })).not.toBeInTheDocument()
    type(slack, 'Webhook URL', 'https://hooks.example.com/a')
    type(slack, /^High failure rate threshold/, '50')
    for (const name of [/^Test /, /^Run failed/]) for (const box of slack.getAllByRole('checkbox', { name }).filter((b) => (b as HTMLInputElement).checked)) fireEvent.click(box)
    fireEvent.click(slack.getByRole('checkbox', { name: 'Quality gate failed' }))
    click('Save', slack)
    expect(await slack.findByText('2 event(s) · Active')).toBeInTheDocument()
    expect(service.upsertPreference).toHaveBeenCalledWith({
      channel: 'slack', enabled: true, events: ['high_failure_rate', 'quality_gate_failed'], failure_rate_threshold: 50, project_id: null,
      email_override: null, slack_webhook_url: 'https://hooks.example.com/a', teams_webhook_url: null,
    })
    expect(toast.success).toHaveBeenCalledWith('Slack notifications saved')
    expect(slack.getByTestId('slack-webhook-saved')).toHaveTextContent('A webhook is saved for hooks.example.com')
  })

  it('already there is changed in place: paused, with the address cleared', async () => {
    await show()
    const mail = card('email')
    fireEvent.click(mail.getByText('Enable Email notifications').nextElementSibling as HTMLElement)
    type(mail, 'Email address override', '')
    click('Save', mail)
    expect(await mail.findByText('1 event(s) · Paused')).toBeInTheDocument()
    expect(service.updatePreference).toHaveBeenCalledWith('mail', expect.objectContaining({ enabled: false, email_override: null, events: ['run_failed'] }))
    expect(service.upsertPreference).not.toHaveBeenCalled()
  })

  it('that cannot be saved says so and keeps what was typed', async () => {
    service.updatePreference.mockRejectedValue(refused)
    await show()
    const mail = card('email')
    type(mail, 'Email address override', 'new@example.com')
    click('Save', mail)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to save Email settings'))
    expect(mail.getByLabelText('Email address override')).toHaveValue('new@example.com')
    expect(mail.getByRole('button', { name: 'Save' })).toBeEnabled()
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('removed reads “Not configured”; a refusal leaves it as it was', async () => {
    service.deletePreference.mockRejectedValueOnce(refused)
    await show()
    const mail = card('email')
    const remove = () => { click('Remove', mail); fireEvent.click(document.querySelector('[data-inline-confirm-action]') as HTMLElement) }
    remove()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to remove preference'))
    expect(mail.getByText('1 event(s) · Active')).toBeInTheDocument()
    remove()
    expect(await mail.findByText('Not configured')).toBeInTheDocument()
    expect(service.deletePreference).toHaveBeenLastCalledWith('mail')
    expect(toast.success).toHaveBeenCalledWith('Email preference removed')
  })

  it.each([
    ['sent', () => service.sendTest.mockResolvedValue(undefined as never), 'success', 'Test Email notification sent!'],
    ['refused with a reason', () => service.sendTest.mockRejectedValue({ response: { data: { detail: 'Mail is off here' } } }), 'error', 'Mail is off here'],
    ['refused without one', () => service.sendTest.mockRejectedValue(refused), 'error', 'Test notification failed'],
  ] as const)('a test that is %s says so', async (_what, answer, kind, message) => {
    answer()
    await show()
    click('Send test')
    expect(screen.getByRole('button', { name: 'Send test' })).toBeDisabled()
    await waitFor(() => expect(toast[kind]).toHaveBeenCalledWith(message))
    expect(service.sendTest).toHaveBeenCalledWith('email', 'mail')
    expect(screen.getByRole('button', { name: 'Send test' })).toBeEnabled()
  })

  // The alert goes out when the pass rate is BELOW the threshold, so 100 % is "any failure".
  it('the slider’s two ends say which one alerts at any failure', async () => {
    await show()
    const slider = screen.getByRole('slider')
    expect(slider).toHaveAttribute('max', '100')
    const ends = Array.from(slider.nextElementSibling?.children ?? [], (end) => end.textContent)
    expect(ends).toEqual(['Only when almost all fail', 'Alert at any failure'])
  })

  it('a webhook to be removed is still to be removed when the save was refused', async () => {
    prefs = [{ id: 'slack', channel: 'slack', project_id: null, enabled: true, events: ['run_failed'], failure_rate_threshold: 80, slack_webhook_set: true, slack_webhook_host: 'hooks.example.com' }]
    await show()
    const slack = card('slack')
    click('Remove it', slack)
    service.updatePreference.mockRejectedValueOnce(refused)
    click('Save', slack)
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to save Slack settings'))
    expect(slack.getByTestId('slack-webhook-saved')).toHaveTextContent('will be removed when you save')
    click('Save', slack)
    await waitFor(() => expect(slack.queryByTestId('slack-webhook-saved')).not.toBeInTheDocument())
    expect(service.updatePreference).toHaveBeenLastCalledWith('slack', expect.objectContaining({ slack_webhook_url: '' }))
  })

  it('a webhook saved after another was removed is not announced as going away', async () => {
    const slack = await openSlack()
    const save = async (url: string, calls: number) => {
      type(slack, 'Webhook URL', url)
      click('Save', slack)
      await waitFor(() => expect(toast.success).toHaveBeenCalledTimes(calls))
    }
    await save('https://hooks.example.com/a', 1)
    click('Remove it', slack)
    await save('', 2)
    await waitFor(() => expect(slack.queryByTestId('slack-webhook-saved')).not.toBeInTheDocument())
    await save('https://hooks.example.com/b', 3)
    expect(await slack.findByTestId('slack-webhook-saved')).toHaveTextContent('A webhook is saved for hooks.example.com')
  })

  it('list that cannot be read is asked for again with Retry', async () => {
    service.listPreferences.mockRejectedValueOnce(refused)
    render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><MemoryRouter><MyNotificationsPage /></MemoryRouter></SWRConfig>)
    const notice = within(await screen.findByTestId('my-notifications-unavailable'))
    fireEvent.click(notice.getByRole('button'))
    expect(await screen.findByText('1 event(s) · Active')).toBeInTheDocument()
  })
})

describe('the history', () => {
  const open = async () => { await show(); click('View notification history →'); await screen.findByText('Recent Notifications') }

  it('lists what was sent; Dismiss marks one read, Mark all read the rest', async () => {
    await open()
    expect(await screen.findByText('Build 42 failed')).toBeInTheDocument()
    expect(screen.getByText(/^SLACK · high failure rate · /)).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss' })[0])
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Dismiss' })).toHaveLength(1))
    expect(service.markRead).toHaveBeenCalledWith('n1')
    click('Mark all read')
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Dismiss' })).not.toBeInTheDocument())
    expect(screen.getByText('Build 41 is mostly red')).toBeInTheDocument()
    click('Hide')
    expect(screen.queryByText('Recent Notifications')).not.toBeInTheDocument()
  })

  it('says when there is none', async () => {
    logs = []
    await open()
    expect(await screen.findByText('No notifications yet.')).toBeInTheDocument()
  })

  it('that cannot be read says so', async () => {
    service.listHistory.mockRejectedValue(refused)
    await open()
    await waitFor(() => expect(service.listHistory).toHaveBeenCalled())
    await waitFor(() => expect(document.querySelector('.animate-spin')).toBeNull(), { timeout: 500 })
    const reason = screen.getByRole('alert')
    expect(reason).toHaveTextContent(/could not load its data/)
    service.listHistory.mockImplementation(async () => logs as never)
    click('Retry', within(reason))
    expect(await screen.findByText('Build 42 failed')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
