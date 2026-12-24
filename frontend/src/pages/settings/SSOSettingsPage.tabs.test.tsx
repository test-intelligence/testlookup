/**
 * SSO & Identity: the SAML form, the connection test, SCIM tokens (the raw
 * token shown once), identity events and sync status. The real tab hook runs
 * over a replaced service.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import * as sso from '@/services/ssoService'
import { useAuthStore } from '@/store/authStore'
import SSOSettingsPage from './SSOSettingsPage'

vi.mock('@/services/ssoService', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/services/ssoService')>(),
  listSSOConfigs: vi.fn(), createSSOConfig: vi.fn(), updateSSOConfig: vi.fn(), testSSOConnection: vi.fn(), deleteSSOConfig: vi.fn(),
  listSCIMTokens: vi.fn(), createSCIMToken: vi.fn(), revokeSCIMToken: vi.fn(),
  listIdentityEvents: vi.fn(), getIdentitySyncStatus: vi.fn(),
  listSCIMGroups: vi.fn(), getScimDeleteAction: vi.fn(),
}))
vi.mock('@/services/projectsService', () => ({ projectsService: { list: () => Promise.resolve([]) } }))
const service = vi.mocked(sso)

const config = {
  id: 'cfg-1', display_name: 'Corp Okta', provider_type: 'SAML', idp_entity_id: 'urn:idp', idp_sso_url: 'https://idp.test/sso',
  idp_slo_url: null, idp_certificate_fingerprint: 'AA:BB:CC:DD:EE:FF:00:11:22', sp_entity_id: 'urn:sp', sp_acs_url: 'https://app.test/acs',
  audience: null, role_mapping: null, default_role: 'VIEWER', group_attribute: null, enforcement_mode: 'OPTIONAL', is_active: false,
  last_test_at: null, last_test_success: null, last_test_error: null, created_at: '2026-08-01T00:00:00Z', updated_at: null,
} as sso.SSOConfig
const token = (over: Partial<sso.SCIMToken> = {}): sso.SCIMToken => ({
  id: 'tok-1', name: 'Okta sync', token_hint: 'scim_…9f', sso_config_id: null, is_active: true, last_used_at: null,
  expires_at: null, created_at: '2026-08-01T00:00:00Z', ...over,
})

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'admin', role: 'ADMIN' } as never })
  service.listSSOConfigs.mockResolvedValue([])
  service.listSCIMTokens.mockResolvedValue([])
  service.listSCIMGroups.mockResolvedValue({ groups: [], roles: [] })
  service.getScimDeleteAction.mockResolvedValue({ action: 'deactivate' })
})
afterEach(() => useAuthStore.setState({ user: null }))

const show = () => render(
  <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
    <MemoryRouter><SSOSettingsPage /></MemoryRouter>
  </SWRConfig>,
)
/** What axios throws for a refused request: a message of its own, and the server's reason in the answer. */
const refused = (detail: string) => Object.assign(new Error('Request failed with status code 409'), { response: { status: 409, data: { detail } } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const type = (placeholder: RegExp, value: string) =>
  fireEvent.change(screen.getByPlaceholderText(placeholder), { target: { value } })

describe('SSO configuration', () => {
  async function fillSaml() {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Add SSO Configuration' }))
    type(/^Display Name/, 'Corp')
    type(/^IdP Entity ID/, 'urn:idp')
    type(/^IdP SSO URL/, 'https://idp.test/sso')
    type(/^SP Entity ID/, 'urn:sp')
    type(/^SP ACS URL/, 'https://app.test/acs')
    type(/^Group Attribute/, 'memberOf')
    fireEvent.change(screen.getByDisplayValue('Optional (password login allowed)'), { target: { value: 'SSO_REQUIRED' } })
    fireEvent.change(screen.getByDisplayValue('Default Role: Viewer'), { target: { value: 'TESTER' } })
  }
  const submit = () => fireEvent.submit(screen.getByRole('button', { name: 'Create Configuration' }).closest('form') as HTMLElement)

  it('SAML without its certificate is refused in the page', async () => {
    await fillSaml()
    submit()
    expect(screen.getByText('Please fill in all required fields')).toBeInTheDocument()
    expect(service.createSSOConfig).not.toHaveBeenCalled()
    click('Dismiss')
    expect(screen.queryByText('Please fill in all required fields')).toBeNull()
  })

  it('a SAML configuration is sent whole, and the new one is listed', async () => {
    service.createSSOConfig.mockResolvedValue(config)
    await fillSaml()
    type(/^IdP Certificate/, 'PEM')
    service.listSSOConfigs.mockResolvedValue([config])
    submit()
    expect(await screen.findByRole('heading', { name: 'Corp Okta' })).toBeInTheDocument()
    expect(service.createSSOConfig.mock.calls[0][0]).toMatchObject({
      provider_type: 'SAML', display_name: 'Corp', idp_entity_id: 'urn:idp', idp_sso_url: 'https://idp.test/sso',
      idp_certificate: 'PEM', sp_entity_id: 'urn:sp', sp_acs_url: 'https://app.test/acs', group_attribute: 'memberOf',
      enforcement_mode: 'SSO_REQUIRED', default_role: 'TESTER',
    })
    expect(screen.queryByRole('button', { name: 'Create Configuration' })).toBeNull()
  })

  it('a refused create keeps the form open with the reason', async () => {
    service.createSSOConfig.mockRejectedValue(refused('Invalid certificate'))
    await fillSaml()
    type(/^IdP Certificate/, 'not a cert')
    submit()
    expect(await screen.findByText('Invalid certificate')).toBeInTheDocument()
    expect(screen.getByPlaceholderText(/^Display Name/)).toHaveValue('Corp')
  })

  it('Test Connection answers in the page; one that cannot run is an error', async () => {
    service.listSSOConfigs.mockResolvedValue([config])
    service.testSSOConnection.mockResolvedValueOnce({ success: false, message: 'Certificate expired' } as never)
    service.testSSOConnection.mockRejectedValueOnce(refused('Gateway timeout'))
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Test Connection' }))
    expect(await screen.findByText('Certificate expired')).toBeInTheDocument()
    click('Test Connection')
    expect(await screen.findByText('Gateway timeout')).toBeInTheDocument()
  })
})

describe('SCIM tokens', () => {
  const openTab = async () => {
    show()
    click('SCIM Tokens')
    await screen.findByRole('heading', { name: 'SCIM Provisioning Tokens' })
  }

  it('a new token is shown once: Dismiss takes it off the page for good', async () => {
    service.createSCIMToken.mockResolvedValue({ ...token(), raw_token: 'raw-once' })
    await openTab()
    expect(screen.getByRole('button', { name: 'Generate Token' })).toBeDisabled()
    type(/Token name/, '  Okta sync ')
    service.listSCIMTokens.mockResolvedValue([token()])
    click('Generate Token')
    expect(await screen.findByText('raw-once')).toBeInTheDocument()
    expect(service.createSCIMToken).toHaveBeenCalledWith('Okta sync')
    expect(await screen.findByText('scim_…9f')).toBeInTheDocument()
    click('Dismiss')
    expect(screen.queryByText('raw-once')).toBeNull()
  })

  it('a refused create shows the reason and no token', async () => {
    service.createSCIMToken.mockRejectedValue(refused('Too many tokens'))
    await openTab()
    type(/Token name/, 'x')
    click('Generate Token')
    expect(await screen.findByText('Too many tokens')).toBeInTheDocument()
    expect(screen.queryByText(/New token created/)).toBeNull()
  })

  it('a revoked token offers no Revoke; a refused revoke is said', async () => {
    service.listSCIMTokens.mockResolvedValue([token(), token({ id: 'tok-2', name: 'Old', is_active: false })])
    service.revokeSCIMToken.mockRejectedValue(refused('Not allowed'))
    await openTab()
    expect(screen.getByText('Revoked')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Revoke' })).toHaveLength(1)
    click('Revoke')
    fireEvent.click(screen.getAllByRole('button', { name: 'Revoke' }).slice(-1)[0])
    expect(await screen.findByText('Not allowed')).toBeInTheDocument()
    expect(service.revokeSCIMToken).toHaveBeenCalledWith('tok-1')
  })
})

describe('Identity events and sync status', () => {
  const event = { id: 'ev-1', event_type: 'sso_login', actor_name: 'Alice', ip_address: '10.0.0.1', success: true, created_at: '2026-08-01T12:00:00Z' }

  it('lists who did what from where, over 30 days', async () => {
    service.listIdentityEvents.mockResolvedValue({ total: 1, items: [event] } as never)
    show()
    click('Identity Events')
    expect(await screen.findByText('by Alice')).toBeInTheDocument()
    expect(screen.getByText('10.0.0.1')).toBeInTheDocument()
    expect(service.listIdentityEvents).toHaveBeenCalledWith({ days: 30, page_size: 50 })
  })

  it('a sign-in that never happened reads "Never", not a date', async () => {
    service.getIdentitySyncStatus.mockResolvedValue({
      total_federated_users: 12, last_sso_login_at: '2026-08-01T18:00:00Z', last_scim_sync_at: null, recent_failures: 3, recent_events: [event],
    } as never)
    show()
    click('Sync Status')
    const stat = async (label: string) => (await screen.findByText(label)).parentElement
    expect(await stat('Federated Users')).toHaveTextContent('12')
    expect(await stat('Last SSO Login')).toHaveTextContent('Aug 1, 2026')
    expect(await stat('Last SCIM Sync')).toHaveTextContent('Never')
    expect(await stat('Failures (24h)')).toHaveTextContent('3')
    expect(screen.getByText('sso_login')).toBeInTheDocument()
  })

  it('a failed tab offers Retry, which reads again', async () => {
    service.listIdentityEvents.mockRejectedValueOnce(new Error('503'))
    service.listIdentityEvents.mockResolvedValueOnce({ total: 0, items: [] })
    show()
    click('Identity Events')
    expect(await screen.findByText(/Could not load this tab: 503/)).toBeInTheDocument()
    expect(screen.queryByText('No identity events found.')).toBeNull()
    click('Retry')
    await waitFor(() => expect(screen.getByText('No identity events found.')).toBeInTheDocument())
  })
})
