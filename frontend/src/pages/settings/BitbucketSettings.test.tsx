import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { useProjectStore, ALL_PROJECTS_ID } from '@/store/projectStore'
import { bitbucketService } from '@/services/bitbucketService'
import { prDraftSettingsService } from '@/services/prDraftSettingsService'
import BitbucketSettings from './BitbucketSettings'

vi.mock('@/services/bitbucketService', () => ({
  bitbucketService: { get: vi.fn(), save: vi.fn(), disconnect: vi.fn() },
}))
vi.mock('@/services/prDraftSettingsService', () => ({
  prDraftSettingsService: { get: vi.fn(), update: vi.fn(), rotate: vi.fn(), test: vi.fn() },
}))

const service = vi.mocked(bitbucketService)
const drafts = vi.mocked(prDraftSettingsService)
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const edit = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
function show(hash = '') {
  render(<MemoryRouter initialEntries={['/settings/integrations' + hash]}><BitbucketSettings /></MemoryRouter>)
}

beforeEach(() => {
  vi.resetAllMocks()
  useProjectStore.setState({ activeProjectId: 'p1', activeProject: null })
  service.get.mockResolvedValue(null)
})

it('waits for the panel to open and for one project', async () => {
  useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
  show()
  expect(service.get).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Bitbucket pull request drafts'))
  await screen.findByText(/Select a project/)
  expect(service.get).not.toHaveBeenCalled()
})

it.each(['bitbucket_dc', 'bitbucket_cloud'] as const)('saves a separate %s connection and uses its exact binding for consent, signature test and disconnect', async edition => {
  const cloud = edition === 'bitbucket_cloud'
  const url = cloud ? 'https://api.bitbucket.org' : 'https://stash.example.org'
  const row = { id: 'version', repository: 'acme/demo', api_base: url, comment_author: null }
  const settings = {
    enabled: false, target: 'bound', max_cases: 8, acceptance_limit: 50, excluded_paths: [], git_provider: edition,
    excluded_bots: [], comment_enabled: false, repository: row.repository, provider: null, model: null,
    model_warning: false, webhook_path: '/api/v1/webhooks/' + edition, webhook_configured: false,
    auth_kind: 'pat' as const, blockers: [], can_edit: true,
  }
  service.save.mockResolvedValue(row)
  drafts.get.mockResolvedValue(settings)
  drafts.update.mockResolvedValue({ ...settings, enabled: true })
  drafts.rotate.mockResolvedValue({ secret: 'one-time-secret' })
  drafts.test.mockResolvedValue({ success: true, message: 'Local signature passed.' })
  show('#' + edition)
  const base = await screen.findByLabelText('HTTPS base URL')
  if (!cloud) edit('HTTPS base URL', url)
  else expect(base).toHaveAttribute('readonly')
  edit(cloud ? 'Workspace and repository' : 'Project key and repository', row.repository)
  edit(cloud ? 'Repository access token' : 'Personal access token', 'fixture-only-token')
  click('Save Bitbucket connection')
  await screen.findByText('Enable drafts for acme/demo')
  expect(service.save).toHaveBeenCalledWith('p1', edition, {
    expected_id: null, repository: row.repository, api_base: url, token: 'fixture-only-token', comment_author: null,
  })
  expect(screen.queryByDisplayValue('fixture-only-token')).toBeNull()
  expect(screen.queryByText('Generated pytest checks')).toBeNull()
  fireEvent.click(screen.getByLabelText('Enable drafts for acme/demo'))
  click('Save draft settings')
  await screen.findByText('Pull request settings saved.')
  expect(drafts.update).toHaveBeenCalledWith('p1', expect.objectContaining({ enabled: true, git_provider: edition }))
  click('Create webhook secret')
  await screen.findByText('one-time-secret')
  expect(drafts.rotate).toHaveBeenCalledWith('p1', 'bound', edition, false)
  click('Check signature locally')
  await screen.findByText('Local signature passed.')
  expect(drafts.test).toHaveBeenCalledWith('p1', 'bound', edition)
  fireEvent.click(screen.getByLabelText('Enable drafts for acme/demo'))
  drafts.update.mockResolvedValue(settings)
  click('Save draft settings')
  await screen.findByText('Pull request settings saved.')
  click('Disconnect')
  click('Remove connection')
  await screen.findByText('Connection removed.')
  expect(service.disconnect).toHaveBeenCalledWith('p1', edition, row.id)
  expect(screen.queryByText('one-time-secret')).toBeNull()
})

it('drops unsaved credentials and ignores a stale response when the edition changes', async () => {
  let finish: () => void = () => {}
  service.save.mockImplementation(() => new Promise(resolve => {
    finish = () => resolve({ id: 'old', repository: 'other/path', api_base: 'https://example.org', comment_author: null })
  }))
  show('#bitbucket_dc')
  await screen.findByLabelText('Personal access token')
  edit('HTTPS base URL', 'https://example.org')
  edit('Project key and repository', 'other/path')
  edit('Personal access token', 'private-fixture')
  click('Save Bitbucket connection')
  await waitFor(() => expect(service.save).toHaveBeenCalled())
  edit('Bitbucket edition', 'bitbucket_cloud')
  await screen.findByLabelText('Repository access token')
  finish()
  await waitFor(() => expect(screen.getByLabelText('Repository access token')).toHaveValue(''))
  expect(drafts.get).not.toHaveBeenCalled()
  expect(screen.queryByDisplayValue('other/path')).toBeNull()
})
