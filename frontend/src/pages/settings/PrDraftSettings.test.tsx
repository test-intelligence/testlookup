import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { prDraftSettingsService, type DraftSettings } from '@/services/prDraftSettingsService'
import PrDraftSettings from './PrDraftSettings'

vi.mock('@/services/prDraftSettingsService', () => ({
  prDraftSettingsService: { get: vi.fn(), update: vi.fn(), rotate: vi.fn(), test: vi.fn() },
}))
const service = vi.mocked(prDraftSettingsService)
const data: DraftSettings = {
  enabled: false, target: 'current-target', max_cases: 8, acceptance_limit: 50, excluded_paths: [],
  excluded_bots: ['dependabot[bot]', 'renovate[bot]'], comment_enabled: false,
  repository: 'acme/checkout', provider: 'ollama', model: 'example-local', model_warning: true,
  webhook_path: '/api/v1/webhooks/github/projects/p1', webhook_configured: false, auth_kind: 'pat',
  blockers: ['Offline mode blocks GitHub access.'], can_edit: true,
}
it('uses GitLab consent and defaults to signed deliveries, with explicit legacy rotation', async () => {
  const gitlab = { ...data, git_provider: 'gitlab' as const, blockers: [], webhook_path: '/api/v1/webhooks/gitlab/projects/p1' }
  service.get.mockResolvedValue(gitlab)
  service.rotate.mockResolvedValue({ secret: 'example-secret' })
  service.update.mockResolvedValue({ ...gitlab, enabled: true })
  render(<PrDraftSettings projectId="p1" host="gitlab" />)
  await screen.findByText('GitLab webhook')
  fireEvent.click(screen.getByLabelText('Update one merge request note for this project'))
  expect(screen.getByText(/Offline mode always blocks these updates/)).toBeInTheDocument()
  expect(service.get).toHaveBeenCalledWith('p1', 'gitlab')
  fireEvent.click(screen.getByLabelText('Enable drafts for acme/checkout'))
  fireEvent.click(button('Save draft settings'))
  await screen.findByText('Merge request settings saved.')
  expect(service.update).toHaveBeenCalledWith('p1', expect.objectContaining({ git_provider: 'gitlab', enabled: true }))
  fireEvent.click(button('Create webhook secret'))
  await screen.findByText('example-secret')
  expect(service.rotate).toHaveBeenCalledWith('p1', 'current-target', 'gitlab', false)
  fireEvent.click(screen.getByLabelText(/plain secret token/))
  fireEvent.click(button('Rotate webhook secret'))
  fireEvent.click(button('Replace secret'))
  await screen.findByText('A legacy secret token is active.')
  expect(service.rotate).toHaveBeenLastCalledWith('p1', 'current-target', 'gitlab', true)
})

const show = () => render(<PrDraftSettings projectId="p1" />)
const button = (name: string) => screen.getByRole('button', { name })
beforeEach(() => {
  vi.resetAllMocks()
  service.get.mockResolvedValue(data)
})

describe('Pull request draft settings', () => {
  it('identifies the recipient and blocker, saves exact limits and exclusions, and keeps comments opt-in', async () => {
    service.update.mockResolvedValue({ ...data, enabled: true, max_cases: 3 })
    show()
    const toggle = await screen.findByLabelText('Enable drafts for acme/checkout')
    expect((toggle as HTMLInputElement).checked).toBe(false)
    expect(screen.getByText(/ollama \/ example-local/)).toBeDefined()
    expect(screen.getByText(/Offline mode/)).toBeDefined()
    expect(screen.getByText(/proposed reference model/)).toBeDefined()
    fireEvent.click(toggle)
    const count = screen.getByLabelText('Maximum drafts per attempt')
    fireEvent.change(count, { target: { value: '9' } })
    expect((button('Save draft settings') as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(count, { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText(/Excluded paths/), { target: { value: ' vendor/*\n\napi/temp/* ' } })
    fireEvent.change(screen.getByLabelText(/Agent accounts/), { target: { value: 'writer' } })
    fireEvent.change(screen.getByLabelText(/Excluded bot/), { target: { value: 'runner[bot]' } })
    fireEvent.click(button('Save draft settings'))
    await screen.findByText('Pull request settings saved.')
    expect(service.update).toHaveBeenCalledWith('p1', {
      target: 'current-target', enabled: true, max_cases: 3, acceptance_limit: 50, excluded_paths: ['vendor/*', 'api/temp/*'],
      agent_accounts: ['writer'], excluded_bots: ['runner[bot]'], comment_enabled: false,
    })
  })

  it('explains the public link and permission only when comments are enabled', async () => {
    service.update.mockResolvedValue({ ...data, enabled: true, comment_enabled: true })
    show()
    fireEvent.click(await screen.findByLabelText(/Enable drafts/))
    expect(screen.queryByText(/PUBLIC_BASE_URL/)).toBeNull()
    fireEvent.click(screen.getByLabelText('Update one PR comment for this project'))
    expect(screen.getByText(/PUBLIC_BASE_URL/)).toBeVisible()
    fireEvent.click(button('Save draft settings'))
    await screen.findByText('Pull request settings saved.')
    expect(service.update).toHaveBeenCalledWith('p1', expect.objectContaining({ comment_enabled: true }))
  })

  it('validates and saves the low acceptance warning level', async () => {
    service.update.mockResolvedValue({ ...data, acceptance_limit: 60 })
    show()
    const limit = await screen.findByLabelText('Warn below acceptance (%)')
    expect(limit).toHaveValue(50)
    fireEvent.change(limit, { target: { value: '110' } })
    expect(button('Save draft settings')).toBeDisabled()
    fireEvent.change(limit, { target: { value: '60' } })
    fireEvent.click(button('Save draft settings'))
    await screen.findByText('Pull request settings saved.')
    expect(service.update).toHaveBeenCalledWith('p1', expect.objectContaining({ acceptance_limit: 60 }))
  })

  it('uses server authorization to keep project members read-only', async () => {
    service.get.mockResolvedValue({ ...data, can_edit: false })
    show()
    const toggle = await screen.findByLabelText(/Enable drafts/)
    expect((toggle as HTMLInputElement).disabled).toBe(true)
    expect(screen.queryByText('Save draft settings')).toBeNull()
    expect(screen.queryByText('Create webhook secret')).toBeNull()
    expect(screen.queryByText('Send test event')).toBeNull()
  })

  it('shows a new secret once and requires confirmation before replacement', async () => {
    service.rotate.mockResolvedValueOnce({ secret: 'first-value' }).mockResolvedValueOnce({ secret: 'second-value' })
    show()
    fireEvent.click(await screen.findByText('Create webhook secret'))
    await screen.findByText('first-value')
    fireEvent.click(button('Hide secret'))
    expect(screen.queryByText('first-value')).toBeNull()
    fireEvent.click(button('Rotate webhook secret'))
    fireEvent.click(button('Cancel'))
    expect(service.rotate).toHaveBeenCalledTimes(1)
    fireEvent.click(button('Rotate webhook secret'))
    fireEvent.click(button('Replace secret'))
    await screen.findByText('second-value')
    expect(service.rotate).toHaveBeenLastCalledWith('p1', 'current-target')
  })

  it('offers only the local event check for a shared App secret', async () => {
    service.get.mockResolvedValue({ ...data, auth_kind: 'app', webhook_configured: true,
      webhook_path: '/api/v1/webhooks/github/app' })
    service.test.mockResolvedValue({ success: true, message: 'Signed ping passed locally.' })
    show()
    await screen.findByText(/administrator manages/)
    expect(screen.getByText(window.location.origin + '/api/v1/webhooks/github/app')).toBeDefined()
    expect(screen.queryByText('Rotate webhook secret')).toBeNull()
    fireEvent.click(button('Send test event'))
    await screen.findByText('Signed ping passed locally.')
    expect(service.test).toHaveBeenCalledWith('p1', 'current-target')
  })

  it('gives a retry on load failure and keeps unsaved edits on save failure', async () => {
    service.get.mockRejectedValueOnce(new Error('unavailable'))
    service.update.mockRejectedValueOnce(new Error('unavailable'))
    show()
    fireEvent.click(await screen.findByText('Retry'))
    const field = await screen.findByLabelText(/Excluded paths/)
    fireEvent.change(field, { target: { value: 'temporary/*' } })
    fireEvent.click(button('Save draft settings'))
    await waitFor(() => expect(screen.getByRole('alert')).toBeDefined())
    expect((field as HTMLTextAreaElement).value).toBe('temporary/*')
  })
})

it('shows the provisional generated test limits without enabling generation', async () => {
  service.get.mockResolvedValue(data)
  show()
  fireEvent.click(await screen.findByText('Generated pytest checks'))
  expect(screen.getByText(/3 isolated runs, 2 shuffled suite runs and up to 4 changed-line faults/)).toBeVisible()
  expect(screen.getByText(/one automatic correction/)).toBeVisible()
  expect(service.update).not.toHaveBeenCalled()
})
