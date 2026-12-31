/**
 * SSO & Identity Management (admin): SAML and OIDC configurations, SCIM tokens,
 * identity events and sync status.
 *
 * W20 ADM-08b: "Add SSO Configuration" asks for the provider type first; an
 * OIDC configuration takes the issuer, client id, client secret (write-only —
 * the card only says whether one is stored, and can replace it), scopes and the
 * groups claim, and its card shows the redirect URI to register at the IdP.
 *
 * W27b PAN-06: the three questions (activating an enforced configuration,
 * deleting a configuration, revoking a SCIM token) are asked in the page
 * (`InlineConfirm`), never with the browser's prompt: a configuration's inside
 * its card under the action row, a token's right under its row. One question
 * at a time; the strip's own button is the only sender; errors still go to the
 * page banner.
 */
import { Fragment, useState } from 'react';
import {
  type SCIMTokenCreated,
  type SSOConfig,
  type SSOConfigCreate,
  type SSOTestResult,
  createSCIMToken,
  createSSOConfig,
  deleteSSOConfig,
  revokeSCIMToken,
  testSSOConnection,
  updateSSOConfig,
} from '../../services/ssoService';
import { type SSOTab, useSSOTabData } from '../../hooks/useSSOTabData';
import { formatCompactDateTime, formatDay } from '@/utils/formatters'
import PageHeader from '@/components/ui/PageHeader'
import EmptyState from '@/components/ui/EmptyState'
import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import SSORoleMappingEditor from './SSORoleMappingEditor'
import SCIMGroupsSection from './SCIMGroupsSection'
import ScimDeleteActionSection from './ScimDeleteActionSection'
import { helpTopicParam } from '@/components/help/helpTopics'
import { serverReason } from '@/services/apiErrors'
import { usePermissions } from '@/hooks/usePermissions'

const HELP_TOPIC = helpTopicParam('/settings/sso')

/** The question asked in the page, and about what. */
type Confirming = { id: string; action: 'activate' | 'delete' | 'revoke' }

const ACTIVATE_ENFORCED_SENTENCE =
  'Activate SSO enforcement? Password login will stop working for ' +
  'everyone except admins using the fallback. They must sign in ' +
  'through the identity provider.'

/**
 * Activating an SSO_REQUIRED config stops password login for every non-admin
 * in the workspace on their next attempt (auth.py returns 403 "SSO is required
 * for this account"). Every other consequential action on this page already
 * confirms — deleting a config, revoking a SCIM token — and MfaPolicyPage
 * confirms before enabling require_mfa for the same reason. This was the one
 * lockout-capable action that did not.
 *
 * Scoped deliberately: only ACTIVATING, and only in SSO_REQUIRED mode.
 * Deactivating restores password login, and an OPTIONAL config leaves it
 * available, so neither needs a question. A question on every toggle would be
 * friction that trains people to click through it.
 */
const activationLocksPeopleOut = (config: SSOConfig) =>
  !config.is_active && config.enforcement_mode === 'SSO_REQUIRED'

export default function SSOSettingsPage() {
  const { isAdmin } = usePermissions();
  const [tab, setTab] = useState<SSOTab>('config');
  // Every SSO endpoint is ADMIN-only: a QA lead (who can open the route) is
  // told so, and nothing is asked (it was a raw 403 over "No SSO configurations").
  const { data, isLoading: loading, error: loadError, refresh } = useSSOTabData(tab, isAdmin);
  const { configs, scimTokens, events, syncStatus } = data;
  const [error, setError] = useState<string | null>(null);

  // SSO Config form
  const [showForm, setShowForm] = useState(false);
  const [formData, setFormData] = useState<Partial<SSOConfigCreate>>({});
  const [testResult, setTestResult] = useState<SSOTestResult | null>(null);
  const [newToken, setNewToken] = useState<SCIMTokenCreated | null>(null);
  const [tokenName, setTokenName] = useState('');
  const [confirming, setConfirming] = useState<Confirming | null>(null);
  const [secretDraft, setSecretDraft] = useState<Record<string, string>>({});
  const isOidcForm = formData.provider_type === 'OIDC';


  const handleCreateConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    const missing = isOidcForm
      ? !formData.display_name || !formData.oidc_issuer || !formData.oidc_client_id || !formData.oidc_client_secret
      : !formData.display_name || !formData.idp_entity_id || !formData.idp_sso_url || !formData.idp_certificate || !formData.sp_entity_id || !formData.sp_acs_url;
    if (missing) {
      setError('Please fill in all required fields');
      return;
    }
    // Send only the chosen type's fields (switching type keeps what was typed, but does not send it).
    const { oidc_issuer, oidc_client_id, oidc_client_secret, oidc_scopes, oidc_groups_claim,
      idp_entity_id, idp_sso_url, idp_slo_url, idp_certificate, sp_entity_id, sp_acs_url, audience, group_attribute,
      ...common } = formData;
    const payload: SSOConfigCreate = isOidcForm
      ? { ...common, display_name: formData.display_name ?? '', provider_type: 'OIDC', oidc_issuer, oidc_client_id,
          oidc_client_secret, oidc_scopes: oidc_scopes || undefined, oidc_groups_claim: oidc_groups_claim || undefined }
      : { ...common, display_name: formData.display_name ?? '', provider_type: 'SAML', idp_entity_id, idp_sso_url,
          idp_slo_url, idp_certificate, sp_entity_id, sp_acs_url, audience, group_attribute };
    try {
      await createSSOConfig(payload);
      setShowForm(false);
      setFormData({});
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to create SSO config');
    }
  };

  // Sends the toggle. Activating an enforced configuration asks first, in its
  // card (`activationLocksPeopleOut`); that strip's Activate calls this.
  const handleToggleActive = async (config: SSOConfig) => {
    try {
      await updateSSOConfig(config.id, { is_active: !config.is_active });
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to toggle SSO config');
    }
  };

  const handleToggleLinking = async (config: SSOConfig, allowed: boolean) => {
    try {
      await updateSSOConfig(config.id, { link_existing_accounts_by_email: allowed });
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to change account linking');
    }
  };

  const handleTestConnection = async (configId: string) => {
    try {
      const result = await testSSOConnection(configId);
      setTestResult(result);
    } catch (err) {
      setError(serverReason(err) ?? 'Test connection failed');
    }
  };

  const handleReplaceSecret = async (configId: string) => {
    const value = (secretDraft[configId] || '').trim();
    if (!value) return;
    try {
      await updateSSOConfig(configId, { oidc_client_secret: value });
      setSecretDraft(d => ({ ...d, [configId]: '' }));
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to replace the client secret');
    }
  };

  const handleDeleteConfig = async (configId: string) => {
    try {
      await deleteSSOConfig(configId);
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to delete SSO config');
    }
  };

  const handleCreateToken = async () => {
    if (!tokenName.trim()) return;
    try {
      const created = await createSCIMToken(tokenName.trim());
      setNewToken(created);
      setTokenName('');
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to create SCIM token');
    }
  };

  const handleRevokeToken = async (tokenId: string) => {
    try {
      await revokeSCIMToken(tokenId);
      refresh();
    } catch (err) {
      setError(serverReason(err) ?? 'Failed to revoke SCIM token');
    }
  };

  const tabs: { key: SSOTab; label: string }[] = [
    { key: 'config', label: 'SSO Configuration' },
    { key: 'scim', label: 'SCIM Tokens' },
    { key: 'events', label: 'Identity Events' },
    { key: 'sync', label: 'Sync Status' },
  ];

  if (!isAdmin) {
    return (
      <div className="space-y-4">
        <PageHeader compact title="SSO & Identity Management" helpTopic={HELP_TOPIC} />
        <EmptyState
          title="Admin access required"
          description="Only administrators can manage single sign-on, SCIM provisioning and identity events."
        />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="SSO & Identity Management"
        subtitle="Configure SAML or OIDC single sign-on, manage SCIM provisioning tokens, and monitor identity events."
        helpTopic={HELP_TOPIC}
      />

      {/* Tab navigation */}
      <div className="flex gap-1 border-b border-[var(--color-border)]">
        {tabs.map(t => (
          <button
            key={t.key}
            onClick={() => { setTab(t.key); setConfirming(null); }}
            className={`px-4 py-2 text-sm font-medium rounded-t-lg ${
              tab === t.key
                ? 'bg-[var(--color-bg-secondary)] text-[var(--color-text)] border-b-2 border-[var(--color-border)]'
                : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* An action's failure: Dismiss clears it. */}
      {error && (
        <div className="bg-[var(--status-failed-bg)]/30 border border-[var(--status-failed-bd)] rounded-lg p-3 text-[var(--status-failed-ink)] text-sm">
          {error}
          <button onClick={() => setError(null)} className="ml-2 text-[var(--status-failed-ink)] hover:text-[var(--status-failed-ink)]">Dismiss</button>
        </div>
      )}

      {/* A failed load: the tab's lists are not drawn, so nothing claims "No SSO
          configurations" it could not read, and Retry asks again (Dismiss could
          not clear it: it cleared the action error only). */}
      {loadError ? (
        <div data-sso-load-error="" className="bg-[var(--status-failed-bg)]/30 border border-[var(--status-failed-bd)] rounded-lg p-3 text-[var(--status-failed-ink)] text-sm">
          Could not load this tab: {loadError}
          <button onClick={() => void refresh()} className="ml-2 underline">Retry</button>
        </div>
      ) : loading ? (
        <div className="text-[var(--color-text-muted)] text-center py-8">Loading…</div>
      ) : (
        <>
          {/* SSO Configuration Tab */}
          {tab === 'config' && (
            <div className="space-y-4">
              <div className="flex justify-between items-center">
                <h2 className="text-lg font-semibold text-[var(--color-text)]">SSO Configurations</h2>
                <button
                  onClick={() => setShowForm(!showForm)}
                  className="btn-primary"
                >
                  {showForm ? 'Cancel' : 'Add SSO Configuration'}
                </button>
              </div>

              {showForm && (
                <form onSubmit={handleCreateConfig} className="bg-[var(--color-bg-secondary)] rounded-lg p-4 space-y-3">
                  <div className="grid grid-cols-2 gap-3">
                    <select
                      aria-label="Provider type"
                      value={formData.provider_type || 'SAML'}
                      onChange={e => setFormData(d => ({ ...d, provider_type: e.target.value as 'SAML' | 'OIDC' }))}
                      className="input text-sm"
                    >
                      <option value="SAML">SAML 2.0</option>
                      <option value="OIDC">OpenID Connect (OIDC)</option>
                    </select>
                    <input
                      placeholder="Display Name *"
                      value={formData.display_name || ''}
                      onChange={e => setFormData(d => ({ ...d, display_name: e.target.value }))}
                      className="input text-sm"
                      required
                    />
                  </div>
                  {isOidcForm ? (
                    <div className="grid grid-cols-2 gap-3">
                      <input
                        placeholder="Issuer URL * (e.g. https://keycloak.example.com/realms/testlookup)"
                        value={formData.oidc_issuer || ''}
                        onChange={e => setFormData(d => ({ ...d, oidc_issuer: e.target.value }))}
                        className="input text-sm"
                        required
                      />
                      <input
                        placeholder="Client ID *"
                        value={formData.oidc_client_id || ''}
                        onChange={e => setFormData(d => ({ ...d, oidc_client_id: e.target.value }))}
                        className="input text-sm"
                        required
                      />
                      <input
                        type="password"
                        autoComplete="new-password"
                        placeholder="Client secret *"
                        value={formData.oidc_client_secret || ''}
                        onChange={e => setFormData(d => ({ ...d, oidc_client_secret: e.target.value }))}
                        className="input text-sm"
                        required
                      />
                      <input
                        placeholder="Scopes (default: openid email profile)"
                        value={formData.oidc_scopes || ''}
                        onChange={e => setFormData(d => ({ ...d, oidc_scopes: e.target.value }))}
                        className="input text-sm"
                      />
                      <input
                        placeholder="Groups claim (default: groups)"
                        value={formData.oidc_groups_claim || ''}
                        onChange={e => setFormData(d => ({ ...d, oidc_groups_claim: e.target.value }))}
                        className="input text-sm"
                      />
                    </div>
                  ) : (
                  <>
                  <div className="grid grid-cols-2 gap-3">
                    <input
                      placeholder="IdP Entity ID *"
                      value={formData.idp_entity_id || ''}
                      onChange={e => setFormData(d => ({ ...d, idp_entity_id: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                      required
                    />
                    <input
                      placeholder="IdP SSO URL *"
                      value={formData.idp_sso_url || ''}
                      onChange={e => setFormData(d => ({ ...d, idp_sso_url: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                      required
                    />
                    <input
                      placeholder="SP Entity ID *"
                      value={formData.sp_entity_id || ''}
                      onChange={e => setFormData(d => ({ ...d, sp_entity_id: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                      required
                    />
                    <input
                      placeholder="SP ACS URL *"
                      value={formData.sp_acs_url || ''}
                      onChange={e => setFormData(d => ({ ...d, sp_acs_url: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                      required
                    />
                    <input
                      placeholder="IdP SLO URL (optional: enables single logout)"
                      value={formData.idp_slo_url || ''}
                      onChange={e => setFormData(d => ({ ...d, idp_slo_url: e.target.value }))}
                      className="input text-sm"
                    />
                    <input
                      placeholder="Group Attribute (e.g., memberOf)"
                      value={formData.group_attribute || ''}
                      onChange={e => setFormData(d => ({ ...d, group_attribute: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                    />
                  </div>
                  <textarea
                    placeholder="IdP Certificate (PEM) *"
                    value={formData.idp_certificate || ''}
                    onChange={e => setFormData(d => ({ ...d, idp_certificate: e.target.value }))}
                    className="w-full bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm font-mono h-32"
                    required
                  />
                  </>
                  )}
                  <div className="flex gap-2">
                    <select
                      value={formData.enforcement_mode || 'OPTIONAL'}
                      onChange={e => setFormData(d => ({ ...d, enforcement_mode: e.target.value as 'OPTIONAL' | 'SSO_REQUIRED' }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                    >
                      <option value="OPTIONAL">Optional (password login allowed)</option>
                      <option value="SSO_REQUIRED">SSO Required (admin fallback only)</option>
                    </select>
                    <select
                      value={formData.default_role || 'VIEWER'}
                      onChange={e => setFormData(d => ({ ...d, default_role: e.target.value }))}
                      className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm"
                    >
                      <option value="VIEWER">Default Role: Viewer</option>
                      <option value="TESTER">Default Role: Tester</option>
                      <option value="QA_ENGINEER">Default Role: QA Engineer</option>
                      <option value="QA_LEAD">Default Role: QA Lead</option>
                    </select>
                  </div>
                  <button type="submit" className="px-4 py-2 bg-[var(--status-passed-bg)] text-[var(--color-text)] rounded hover:bg-[var(--status-passed-bg)] text-sm">
                    Create Configuration
                  </button>
                </form>
              )}

              {/* Config list */}
              {configs.length === 0 && !showForm && (
                <div className="text-center py-8 text-[var(--color-text-muted)]">
                  No SSO configurations. Click "Add SSO Configuration" to get started.
                </div>
              )}

              {configs.map(config => (
                <div key={config.id} className="bg-[var(--color-bg-secondary)] rounded-lg p-4 space-y-2">
                  <div className="flex justify-between items-start">
                    <div>
                      <h3 className="text-[var(--color-text)] font-medium">{config.display_name}</h3>
                      {config.provider_type === 'OIDC' ? (
                        <div data-oidc-config="" className="text-xs text-[var(--color-text-muted)] mt-1 space-y-1">
                          <p>OIDC | Issuer: {config.oidc_issuer}</p>
                          <p>
                            Client: {config.oidc_client_id} · secret{' '}
                            <span className={config.oidc_client_secret_set ? 'text-[var(--status-passed-ink)]' : 'text-[var(--ui-danger)]'}>
                              {config.oidc_client_secret_set ? '(set)' : '(not set)'}
                            </span>
                            {' '}· scopes: {config.oidc_scopes || 'openid email profile'}
                          </p>
                          <p>Redirect URI (register it at the IdP): <code className="font-mono">{config.oidc_redirect_uri}</code></p>
                        </div>
                      ) : (
                        <>
                          <p className="text-xs text-[var(--color-text-muted)] mt-1">
                            {config.provider_type} | Entity: {config.idp_entity_id}
                          </p>
                          <p className="text-xs text-[var(--color-text-muted)] mt-1">
                            Cert fingerprint: {config.idp_certificate_fingerprint.slice(0, 16)}...
                          </p>
                          {/* W20 ADM-08c: IdP-initiated single logout is served only while an IdP SLO URL is set. */}
                          <p data-slo="" className="text-xs text-[var(--color-text-muted)] mt-1">
                            {config.idp_slo_url
                              ? <>Single logout: on: signing out at the IdP ends TestLookup sessions (answers {config.idp_slo_url})</>
                              : 'Single logout: off (no IdP SLO URL)'}
                          </p>
                        </>
                      )}
                    </div>
                    <div className="flex items-center gap-2">
                      <span className={`px-2 py-0.5 rounded text-xs ${config.is_active ? 'bg-[var(--status-passed-bg)]/40 text-[var(--status-passed-ink)]' : 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)]'}`}>
                        {config.is_active ? 'Active' : 'Inactive'}
                      </span>
                      <span className={`px-2 py-0.5 rounded text-xs ${config.enforcement_mode === 'SSO_REQUIRED' ? 'bg-[var(--status-skipped-bg)]/40 text-[var(--status-skipped-ink)]' : 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)]'}`}>
                        {config.enforcement_mode === 'SSO_REQUIRED' ? 'Enforced' : 'Optional'}
                      </span>
                    </div>
                  </div>
                  <div className="flex gap-2 pt-2">
                    <button
                      onClick={() => {
                        if (activationLocksPeopleOut(config)) {
                          setConfirming({ id: config.id, action: 'activate' });
                        } else {
                          setConfirming(null);
                          void handleToggleActive(config);
                        }
                      }}
                      className="px-3 py-1 text-xs bg-[var(--color-bg-card)] rounded hover:bg-[var(--color-bg-hover)] text-[var(--color-text-secondary)]"
                    >
                      {config.is_active ? 'Deactivate' : 'Activate'}
                    </button>
                    <button onClick={() => handleTestConnection(config.id)} className="px-3 py-1 text-xs bg-[var(--color-bg-hover)] rounded hover:text-[var(--color-text)] text-[var(--color-text-secondary)]">
                      Test Connection
                    </button>
                    <button onClick={() => setConfirming({ id: config.id, action: 'delete' })} className="px-3 py-1 text-xs bg-[var(--status-failed-bg)]/50 rounded hover:bg-[var(--status-failed-bg)] text-[var(--status-failed-ink)]">
                      Delete
                    </button>
                  </div>
                  {confirming?.id === config.id && confirming.action === 'activate' && activationLocksPeopleOut(config) && (
                    <InlineConfirm
                      message={ACTIVATE_ENFORCED_SENTENCE}
                      confirmLabel="Activate"
                      onConfirm={() => { setConfirming(null); void handleToggleActive(config); }}
                      onCancel={() => setConfirming(null)}
                    />
                  )}
                  {confirming?.id === config.id && confirming.action === 'delete' && (
                    <InlineConfirm
                      message="Are you sure you want to delete this SSO configuration?"
                      confirmLabel="Delete"
                      tone="danger"
                      onConfirm={() => { setConfirming(null); void handleDeleteConfig(config.id); }}
                      onCancel={() => setConfirming(null)}
                    />
                  )}
                  {config.provider_type === 'OIDC' && (
                    <div className="flex items-center gap-2 pt-1">
                      <input
                        type="password"
                        autoComplete="new-password"
                        aria-label={`New client secret for ${config.display_name}`}
                        placeholder="New client secret"
                        value={secretDraft[config.id] || ''}
                        onChange={e => setSecretDraft(d => ({ ...d, [config.id]: e.target.value }))}
                        className="input text-xs py-1 !w-64"
                      />
                      <button
                        type="button"
                        onClick={() => void handleReplaceSecret(config.id)}
                        disabled={!(secretDraft[config.id] || '').trim()}
                        className="btn-secondary text-xs px-3 py-1 disabled:opacity-50"
                      >
                        Replace secret
                      </button>
                    </div>
                  )}
                  <label className="flex items-start gap-2 pt-1 text-xs text-[var(--color-text-secondary)]">
                    <input
                      type="checkbox"
                      className="mt-0.5"
                      checked={Boolean(config.link_existing_accounts_by_email)}
                      onChange={e => void handleToggleLinking(config, e.target.checked)}
                    />
                    <span>
                      Link existing accounts by verified e-mail
                      <span className="block text-[var(--color-text-muted)]">
                        When off, a first SSO sign-in with the e-mail of an existing account is refused.
                        Administrator accounts are never linked; they sign in with their password.
                      </span>
                    </span>
                  </label>
                  <SSORoleMappingEditor key={`${config.id}-${config.updated_at ?? ''}`} config={config} onSaved={refresh} />
                  {config.last_test_at && (
                    <p className="text-xs text-[var(--color-text-muted)]">
                      Last test: {formatCompactDateTime(config.last_test_at)} —{' '}
                      <span className={config.last_test_success ? 'text-[var(--status-passed-ink)]' : 'text-[var(--status-failed-ink)]'}>
                        {config.last_test_success ? 'Passed' : `Failed: ${config.last_test_error}`}
                      </span>
                    </p>
                  )}
                </div>
              ))}

              {testResult && (
                <div className={`rounded-lg p-3 text-sm ${testResult.success ? 'bg-[var(--status-passed-bg)]/30 border border-[var(--status-passed-bd)] text-[var(--status-passed-ink)]' : 'bg-[var(--status-failed-bg)]/30 border border-[var(--status-failed-bd)] text-[var(--status-failed-ink)]'}`}>
                  <strong>Test Result:</strong> {testResult.message}
                  <button onClick={() => setTestResult(null)} className="ml-2 underline text-xs">Dismiss</button>
                </div>
              )}
            </div>
          )}

          {/* SCIM Tokens Tab */}
          {tab === 'scim' && (
            <div className="space-y-4">
              <h2 className="text-lg font-semibold text-[var(--color-text)]">SCIM Provisioning Tokens</h2>

              <div className="flex gap-2">
                <input
                  placeholder="Token name"
                  value={tokenName}
                  onChange={e => setTokenName(e.target.value)}
                  className="bg-[var(--color-bg-card)] text-[var(--color-text)] rounded px-3 py-2 text-sm flex-1"
                />
                <button onClick={handleCreateToken} disabled={!tokenName.trim()} className="btn-primary">
                  Generate Token
                </button>
              </div>

              {newToken && (
                <div className="bg-[var(--status-skipped-bg)]/30 border border-[var(--status-skipped-bd)] rounded-lg p-3 text-sm text-[var(--status-skipped-ink)]">
                  <strong>New token created.</strong> Copy it now — it won't be shown again:
                  <code className="block mt-1 bg-[var(--color-bg)] p-2 rounded text-xs font-mono break-all">{newToken.raw_token}</code>
                  <button onClick={() => setNewToken(null)} className="mt-2 text-xs underline">Dismiss</button>
                </div>
              )}

              {scimTokens.length === 0 && (
                <div className="text-center py-8 text-[var(--color-text-muted)]">No SCIM tokens.</div>
              )}

              <div className="space-y-2">
                {scimTokens.map(token => (
                  <Fragment key={token.id}>
                    <div className="bg-[var(--color-bg-secondary)] rounded-lg p-3 flex justify-between items-center">
                      <div>
                        <span className="text-[var(--color-text)] text-sm font-medium">{token.name}</span>
                        <span className="text-[var(--color-text-muted)] text-xs ml-2">{token.token_hint}</span>
                        {token.last_used_at && (
                          <span className="text-[var(--color-text-muted)] text-xs ml-2">Last used: {formatCompactDateTime(token.last_used_at)}</span>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <span className={`px-2 py-0.5 rounded text-xs ${token.is_active ? 'bg-[var(--status-passed-bg)]/40 text-[var(--status-passed-ink)]' : 'bg-[var(--status-failed-bg)]/40 text-[var(--status-failed-ink)]'}`}>
                          {token.is_active ? 'Active' : 'Revoked'}
                        </span>
                        {token.is_active && (
                          <button onClick={() => setConfirming({ id: token.id, action: 'revoke' })} className="px-2 py-1 text-xs bg-[var(--status-failed-bg)]/50 rounded hover:bg-[var(--status-failed-bg)] text-[var(--status-failed-ink)]">
                            Revoke
                          </button>
                        )}
                      </div>
                    </div>
                    {confirming?.id === token.id && confirming.action === 'revoke' && token.is_active && (
                      <div data-in-page-row="">
                        <InlineConfirm
                          message="Revoke this SCIM token?"
                          confirmLabel="Revoke"
                          tone="danger"
                          onConfirm={() => { setConfirming(null); void handleRevokeToken(token.id); }}
                          onCancel={() => setConfirming(null)}
                        />
                      </div>
                    )}
                  </Fragment>
                ))}
              </div>
              {/* W38 (W31 F-2): what a SCIM DELETE does — deactivate (default) or erase. */}
              <ScimDeleteActionSection />
              <SCIMGroupsSection />
            </div>
          )}

          {/* Identity Events Tab */}
          {tab === 'events' && (
            <div className="space-y-4">
              <h2 className="text-lg font-semibold text-[var(--color-text)]">Identity Events (Last 30 Days)</h2>

              {events.length === 0 && (
                <div className="text-center py-8 text-[var(--color-text-muted)]">No identity events found.</div>
              )}

              <div className="space-y-1">
                {events.map(event => (
                  <div key={event.id} className="bg-[var(--color-bg-secondary)] rounded px-3 py-2 flex justify-between items-center text-sm">
                    <div className="flex items-center gap-3">
                      <span aria-hidden="true" className={`w-2 h-2 shrink-0 rounded-full ${event.success ? 'bg-[var(--ui-success)]' : 'bg-[var(--ui-danger)]'}`} />
                      <span className="text-xs text-[var(--color-text-muted)]">{event.success ? 'Succeeded' : 'Failed'}</span>
                      <span className="text-[var(--color-text-secondary)] font-mono text-xs">{event.event_type}</span>
                      {event.actor_name && <span className="text-[var(--color-text-muted)] text-xs">by {event.actor_name}</span>}
                    </div>
                    <div className="flex items-center gap-3">
                      {event.ip_address && <span className="text-[var(--color-text-muted)] text-xs">{event.ip_address}</span>}
                      <span className="text-[var(--color-text-muted)] text-xs">{formatCompactDateTime(event.created_at)}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Sync Status Tab */}
          {tab === 'sync' && syncStatus && (
            <div className="space-y-4">
              <h2 className="text-lg font-semibold text-[var(--color-text)]">Identity Sync Status</h2>

              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                  <div className="text-2xl font-bold text-[var(--color-text)]">{syncStatus.total_federated_users}</div>
                  <div className="text-xs text-[var(--color-text-muted)] mt-1">Federated Users</div>
                </div>
                <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                  <div className="text-2xl font-bold text-[var(--status-passed-ink)]">
                    {syncStatus.last_sso_login_at ? formatDay(syncStatus.last_sso_login_at) : 'Never'}
                  </div>
                  <div className="text-xs text-[var(--color-text-muted)] mt-1">Last SSO Login</div>
                </div>
                <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                  <div className="text-2xl font-bold text-[var(--status-flaky-ink)]">
                    {syncStatus.last_scim_sync_at ? formatDay(syncStatus.last_scim_sync_at) : 'Never'}
                  </div>
                  <div className="text-xs text-[var(--color-text-muted)] mt-1">Last SCIM Sync</div>
                </div>
                <div className="bg-[var(--color-bg-secondary)] rounded-lg p-4 text-center">
                  <div className={`text-2xl font-bold ${syncStatus.recent_failures > 0 ? 'text-[var(--status-failed-ink)]' : 'text-[var(--status-passed-ink)]'}`}>
                    {syncStatus.recent_failures}
                  </div>
                  <div className="text-xs text-[var(--color-text-muted)] mt-1">Failures (24h)</div>
                </div>
              </div>

              {syncStatus.recent_events.length > 0 && (
                <div>
                  <h3 className="text-sm font-medium text-[var(--color-text-secondary)] mb-2">Recent Events</h3>
                  <div className="space-y-1">
                    {syncStatus.recent_events.map(event => (
                      <div key={event.id} className="bg-[var(--color-bg-secondary)] rounded px-3 py-2 flex justify-between items-center text-xs">
                        <div className="flex items-center gap-2">
                          <span aria-hidden="true" className={`w-1.5 h-1.5 shrink-0 rounded-full ${event.success ? 'bg-[var(--ui-success)]' : 'bg-[var(--ui-danger)]'}`} />
                          <span className="text-[var(--color-text-muted)]">{event.success ? 'Succeeded' : 'Failed'}</span>
                          <span className="text-[var(--color-text-secondary)] font-mono">{event.event_type}</span>
                        </div>
                        <span className="text-[var(--color-text-muted)]">{formatCompactDateTime(event.created_at)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
