/**
 * Creating, changing and deleting a feature flag: what is sent, what the table
 * shows once it has read the flags again, and what a refusal leaves behind.
 * The real list hook runs over a small in-memory server.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import toast from 'react-hot-toast'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SwrMutateBridge } from '@/components/SwrMutateBridge'
import { featureFlagService, type FeatureFlag } from '@/services/featureFlagService'
import { useAuthStore } from '@/store/authStore'
import { resetAppMutate } from '@/utils/swrCacheMutate'
import FeatureFlagsPage from './FeatureFlagsPage'

vi.mock('@/services/featureFlagService', () => ({
  featureFlagService: { list: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), history: vi.fn() },
}))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(featureFlagService)
const initialAuth = useAuthStore.getState()
const flag = (key: string, more: Partial<FeatureFlag> = {}): FeatureFlag => ({
  id: key, key, description: `About ${key}`, enabled_global: true, enabled_projects: null, enabled_roles: null, rollout_percent: 100,
  created_at: '2026-09-01T00:00:00Z', updated_at: '2026-09-01T00:00:00Z', updated_by_user_id: null, ...more,
})
/** The flags as the server holds them. */
let stored: FeatureFlag[]

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never })
  stored = [flag('manual_upload'), flag('live_view')]
  service.list.mockImplementation(async () => stored)
  service.create.mockImplementation(async (made) => { stored = [...stored, flag(made.key, made)]; return stored[0] })
  service.update.mockImplementation(async (key, { reason: _reason, ...change }) => {
    stored = stored.map((f) => (f.key === key ? { ...f, ...change } : f))
    return stored[0]
  })
  service.remove.mockImplementation(async (key) => { stored = stored.filter((f) => f.key !== key) })
})
afterEach(() => {
  useAuthStore.setState(initialAuth)
  resetAppMutate()
})

const show = async (ready = 'manual_upload') => {
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}><SwrMutateBridge /><FeatureFlagsPage /></SWRConfig>)
  await screen.findByText(ready)
}
const row = (key: string) => document.querySelector(`tr[data-flag-key="${key}"]`) as HTMLElement
const click = (name: string, within_: HTMLElement = document.body) => fireEvent.click(within(within_).getByRole('button', { name }))
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const rollout = (key: string) => within(row(key)).getByRole('spinbutton')
/** Type a rollout percentage and leave the box. */
const setRollout = (key: string, value: string) => { fireEvent.change(rollout(key), { target: { value } }); fireEvent.blur(rollout(key)) }
/** What axios throws for a refused request: a message of its own, and the server's reason in the answer. */
const refused = Object.assign(new Error('Request failed with status code 409'), { response: { status: 409, data: { detail: 'Not today' } } })

describe('a new flag', () => {
  it('is sent as typed, appears in the table, and the form is blank for the next one', async () => {
    await show()
    click('New Flag')
    type(/^Key/, 'cypress_ingest')
    type('Rollout %', '25')
    type('Description', 'Reads Cypress reports')
    fireEvent.click(screen.getByLabelText('Enable globally on create'))
    click('Create')
    await screen.findByText('cypress_ingest')
    expect(service.create).toHaveBeenCalledWith({ key: 'cypress_ingest', description: 'Reads Cypress reports', enabled_global: true, rollout_percent: 25 })
    expect(toast.success).toHaveBeenCalledWith('cypress_ingest created')
    expect(screen.queryByText('New feature flag')).not.toBeInTheDocument()

    click('New Flag')
    expect(screen.getByLabelText(/^Key/)).toHaveValue('')
    expect(screen.getByLabelText('Rollout %')).toHaveValue(100)
    expect(screen.getByLabelText('Description')).toHaveValue('')
    expect(screen.getByLabelText('Enable globally on create')).not.toBeChecked()
    click('Cancel')
    expect(screen.queryByText('New feature flag')).not.toBeInTheDocument()
    expect(service.create).toHaveBeenCalledTimes(1)
  })

  it.each(['', 'Cypress', '1st_flag', 'has-dash', 'two words'])('with the key “%s” is not sent', async (key) => {
    await show()
    click('New Flag')
    type(/^Key/, key)
    click('Create')
    expect(toast.error).toHaveBeenCalledWith('Key must be snake_case (lowercase + underscores)')
    expect(service.create).not.toHaveBeenCalled()
  })

  it('that is refused keeps what was typed', async () => {
    service.create.mockRejectedValue(refused)
    await show()
    click('New Flag')
    type(/^Key/, 'manual_upload')
    click('Create')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to create: Not today'))
    expect(screen.getByLabelText(/^Key/)).toHaveValue('manual_upload')
  })
})

describe('the table', () => {
  it('a new rollout is sent with the reason when the box is left; the same number again is not', async () => {
    await show()
    type('Reason for the next change', ' slow start ')
    setRollout('live_view', '25')
    await waitFor(() => expect(screen.getByLabelText('Reason for the next change')).toHaveValue(''))
    expect(service.update).toHaveBeenCalledWith('live_view', { rollout_percent: 25, reason: 'slow start' })
    // Known to be 25 now, so leaving the box again asks for nothing.
    await waitFor(() => expect(rollout('live_view')).toHaveAttribute('value', '25'))
    fireEvent.blur(rollout('live_view'))
    fireEvent.blur(rollout('manual_upload'))
    expect(service.update).toHaveBeenCalledTimes(1)
  })

  it('an emptied rollout box does not turn the flag off for everyone', async () => {
    await show()
    setRollout('manual_upload', '')
    await waitFor(() => expect(service.list).toHaveBeenCalled())
    expect(service.update).not.toHaveBeenCalledWith('manual_upload', { rollout_percent: 0 })
  })

  it.each(['', '101', '-1', '12.5'])('a rollout of “%s” is refused, and the box shows the stored one again', async (value) => {
    await show()
    setRollout('manual_upload', value)
    expect(toast.error).toHaveBeenCalledWith('Rollout must be a whole number from 0 to 100. Nothing was changed.')
    expect(rollout('manual_upload')).toHaveValue(100)
    expect(service.update).not.toHaveBeenCalled()
  })

  it('0 can still be typed: the flag is then off for everyone', async () => {
    await show()
    setRollout('manual_upload', '0')
    await waitFor(() => expect(service.update).toHaveBeenCalledWith('manual_upload', { rollout_percent: 0 }))
  })

  it('ON turns to OFF once the server has it', async () => {
    await show()
    click('Toggle live_view')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Toggle live_view' })).toHaveTextContent('OFF'))
    expect(screen.getByRole('button', { name: 'Toggle manual_upload' })).toHaveTextContent('ON')
    expect(toast.success).toHaveBeenCalledWith('live_view: disabled')
  })

  it.each([
    ['toggle', () => click('Toggle live_view'), 'Failed to update live_view: Not today'],
    ['rollout', () => setRollout('live_view', '25'), 'Failed to update rollout: Not today'],
  ])('a refused %s says why, and keeps the reason for another try', async (_what, change, message) => {
    service.update.mockRejectedValue(refused)
    await show()
    type('Reason for the next change', 'demo')
    change()
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith(message))
    expect(screen.getByRole('button', { name: 'Toggle live_view' })).toHaveTextContent('ON')
    expect(screen.getByLabelText('Reason for the next change')).toHaveValue('demo')
    expect(toast.success).not.toHaveBeenCalled()
  })

  it('a deleted flag leaves the table; a refused one stays, with the reason', async () => {
    await show()
    click('Delete flag live_view')
    click('Delete')
    await waitFor(() => expect(row('live_view')).toBeNull())
    expect(service.remove).toHaveBeenCalledWith('live_view')
    expect(toast.success).toHaveBeenCalledWith('live_view deleted')

    service.remove.mockRejectedValue(refused)
    click('Delete flag manual_upload')
    click('Delete')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to delete: Not today'))
    expect(row('manual_upload')).toBeInTheDocument()
  })

  it('says when there are no flags, and when they cannot be read', async () => {
    stored = []
    await show('No feature flags defined yet.')
    service.list.mockRejectedValue(refused)
    await show('Could not load feature flags')
  })
})

describe('Edit', () => {
  const edit = async (key = 'live_view') => { await show(); click('Edit', row(key)) }

  it('limits a flag to projects and roles, and opens it again when both lists are emptied', async () => {
    await edit()
    type('Description', 'For two teams')
    type(/^Enabled projects/, '["p1"]')
    type(/^Enabled roles/, '["ADMIN", "QA_LEAD"]')
    type(/^Reason for this change/, ' pilot ')
    click('Save')
    await waitFor(() => expect(row('live_view')).toHaveTextContent('1p / 2r'))
    expect(service.update).toHaveBeenLastCalledWith('live_view', { description: 'For two teams', enabled_projects: ['p1'], enabled_roles: ['ADMIN', 'QA_LEAD'], reason: 'pilot' })
    expect(row('live_view')).toHaveTextContent('For two teams')
    expect(toast.success).toHaveBeenCalledWith('Flag updated')

    await waitFor(() => expect(screen.queryByLabelText(/^Enabled projects/)).not.toBeInTheDocument())
    click('Edit', row('live_view'))
    type(/^Enabled projects/, '[]')
    type(/^Enabled roles/, '[]')
    click('Save')
    await waitFor(() => expect(row('live_view')).toHaveTextContent('all'))
    expect(service.update).toHaveBeenLastCalledWith('live_view', { description: 'For two teams', enabled_projects: null, enabled_roles: null })
  })

  it.each([/^Enabled projects/, /^Enabled roles/])('a list that is not JSON is not sent (%s)', async (field) => {
    await edit()
    type(field, '[p1')
    click('Save')
    expect(toast.error).toHaveBeenCalledWith('Invalid JSON for scope fields')
    expect(service.update).not.toHaveBeenCalled()
    expect(screen.getByLabelText(field)).toHaveValue('[p1')
  })

  it.each<[RegExp, string]>([
    [/^Enabled projects/, '"p1"'], [/^Enabled projects/, 'null'], [/^Enabled roles/, '"QA_LEAD"'], [/^Enabled roles/, '{"QA_LEAD": true}'],
  ])('what is not a list is refused (%s: %s), and stays to be corrected', async (field, text) => {
    await edit()
    type(field, text)
    click('Save')
    expect(toast.error).toHaveBeenCalledWith('Enabled projects and enabled roles must each be a list in square brackets. Nothing was saved.')
    expect(service.update).not.toHaveBeenCalled()
    expect(screen.getByLabelText(field)).toHaveValue(text)
  })

  it('a single project without the brackets does not open the flag to every project', async () => {
    stored = [flag('live_view', { enabled_projects: ['p0'] }), flag('manual_upload')]
    await edit()
    type(/^Enabled projects/, '"p1"')
    click('Save')
    await waitFor(() => expect(vi.mocked(toast.success).mock.calls.length + vi.mocked(toast.error).mock.calls.length).toBe(1))
    expect(service.update).not.toHaveBeenCalledWith('live_view', expect.objectContaining({ enabled_projects: null }))
  })

  it('a refused save says why and keeps the form; Cancel closes it', async () => {
    service.update.mockRejectedValue(refused)
    await edit()
    type('Description', 'Changed')
    click('Save')
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Failed to save: Not today'))
    expect(screen.getByLabelText('Description')).toHaveValue('Changed')
    click('Cancel')
    expect(screen.queryByLabelText('Description')).not.toBeInTheDocument()
    expect(row('live_view')).toHaveTextContent('About live_view')
  })
})

describe('History', () => {
  it.each([
    ['cannot be read', () => service.history.mockRejectedValue(refused), 'Could not load the history.'],
    ['is empty', () => service.history.mockResolvedValue([]), 'No recorded changes.'],
  ])('says so when it %s; its button opens and closes it', async (_what, answer, sentence) => {
    answer()
    await show()
    click('History of live_view')
    expect(await screen.findByText(sentence)).toBeInTheDocument()
    expect(service.history).toHaveBeenCalledWith('live_view')
    click('History of live_view')
    expect(screen.queryByText(sentence)).not.toBeInTheDocument()
  })

  it('that could not be read is read by Retry, and again when the flag changes while it is open', async () => {
    const entry = (reason: string) => ({ action: 'update', actor_name: 'sam', changed_fields: ['enabled_global'], reason, created_at: '2026-09-01T00:00:00Z' })
    service.history.mockRejectedValueOnce(refused).mockResolvedValueOnce([entry('first')]).mockResolvedValue([entry('second'), entry('first')])
    service.update.mockImplementation(async (key) => { stored = stored.map((f) => (f.key === key ? { ...f, enabled_global: false, updated_at: '2026-09-02T00:00:00Z' } : f)); return stored[0] })
    await show()
    click('History of live_view')
    await screen.findByText('Could not load the history.')
    click('Retry')
    expect(await screen.findByText('“first”')).toBeInTheDocument()
    click('Toggle live_view')
    expect(await screen.findByText('“second”')).toBeInTheDocument()
  })
})
