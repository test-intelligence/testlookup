import { useEffect, useState } from 'react'
import { Save } from 'lucide-react'
import toast from 'react-hot-toast'
import PageHeader from '@/components/ui/PageHeader'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { serverReason } from '@/services/apiErrors'
import { appSettingsService, type StorageConfigRead, type StorageConfigUpdate } from '@/services/appSettingsService'
import { usePermissions } from '@/hooks/usePermissions'
import Field from '@/components/ui/Field'
import SecretProvidersCard from './SecretProvidersCard'
import SuiteParityCard from './SuiteParityCard'
import DataUpgradeCard from './DataUpgradeCard'
import { helpTopicParam } from '@/components/help/helpTopics'
import {
  COLLECTION_PREFIX_HELP,
  COLLECTION_PREFIX_PLACEHOLDER,
  prefixFieldValue,
  prefixInUseLine,
  refusalSentence,
} from '@/components/settings/embeddingIndexModel'

const HELP_TOPIC = helpTopicParam('/settings/storage')

/**
 * One store's connection: a SOLID status dot, the store's name, and the word. The dot used the chip tint
 * (`--status-<s>-bg`, the status colour at 15 %), about 1.2:1 on the card, and was the only sign (issue 986).
 */
function StoreStatus({ name, connected }: { name: string; connected: boolean }) {
  return (
    <>
      <span
        aria-hidden="true"
        className={`w-2 h-2 shrink-0 rounded-full ${connected ? 'bg-[var(--ui-success)]' : 'bg-[var(--ui-danger)]'}`}
      />
      <span className="text-sm text-[var(--color-text-secondary)]">{name}</span>
      <span
        data-store-status={connected ? 'connected' : 'unreachable'}
        className={`ml-auto text-xs ${connected ? 'text-[var(--color-text-muted)]' : 'text-[var(--ui-danger-ink)]'}`}
      >
        {connected ? 'Connected' : 'Unreachable'}
      </span>
    </>
  )
}

export default function StoragePage() {
  const { isAdmin } = usePermissions()
  const [config, setConfig] = useState<StorageConfigRead | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState<StorageConfigUpdate>({})
  // W12 SRCH-02: a changed Collection prefix's 422 sentence, shown under the field.
  const [prefixRefusal, setPrefixRefusal] = useState<string | null>(null)

  useEffect(() => {
    appSettingsService.getStorageConfig()
      .then(cfg => {
        setConfig(cfg)
        setForm({
          storage_backend: cfg.storage_backend,
          chroma_host: cfg.chroma_host,
          chroma_port: cfg.chroma_port,
          // The field shows the PREFIX the stored value means (a legacy default or an invalid value: none).
          chroma_collection: prefixFieldValue(cfg),
          minio_endpoint: cfg.minio_endpoint,
          minio_bucket_name: cfg.minio_bucket_name,
          minio_use_ssl: cfg.minio_use_ssl,
        })
      })
      .catch(() => toast.error('Could not load storage configuration'))
      .finally(() => setLoading(false))
  }, [])

  async function handleSave(e: React.FormEvent) {
    e.preventDefault()
    // An untouched prefix field sends the STORED value back (the PUT is today's); an edited one is validated by
    // the server, whose 422 sentence shows under the field instead of a toast.
    const prefixEdited = config !== null && (form.chroma_collection ?? '') !== prefixFieldValue(config)
    const payload = config !== null && !prefixEdited ? { ...form, chroma_collection: config.chroma_collection } : form
    setPrefixRefusal(null)
    setSaving(true)
    try {
      const updated = await appSettingsService.updateStorageConfig(payload, prefixEdited ? { suppressToast: true } : undefined)
      setConfig(updated)
      setForm(prev => ({ ...prev, chroma_collection: prefixFieldValue(updated) }))
      toast.success('Storage configuration saved')
    } catch (err: unknown) {
      const refusal = prefixEdited ? refusalSentence(err) : null
      if (refusal) {
        setPrefixRefusal(refusal)
        return
      }
      // Surface the server's reason. A bare `catch {}` here reported only
      // "Failed to save storage configuration", so a rejected bucket name or a
      // 422 on a specific field gave the operator nothing to act on. The
      // sibling settings pages (SeedDataPage) already read response.data.detail.
      const detail = serverReason(err)
      toast.error(
        detail
          ? `Failed to save storage configuration: ${detail}`
          : 'Failed to save storage configuration',
      )
    } finally {
      setSaving(false)
    }
  }

  function upd(field: keyof StorageConfigUpdate, value: unknown) {
    setForm(prev => ({ ...prev, [field]: value }))
  }

  if (loading) return <div className="flex justify-center py-16"><LoadingSpinner size="lg" /></div>
  if (!config) return null
  const prefixInUse = prefixInUseLine(config)

  return (
    <div className="space-y-4">
      <PageHeader
        compact
        title="Data & Storage"
        subtitle="Database connections, object storage, and vector store"
        helpTopic={HELP_TOPIC}
      />

      <form onSubmit={handleSave} className="space-y-4">
        {/* Two columns at >= 1280 px (UX redesign P5): the status strip on top,
            the two editable stores side by side under it. */}
        <div data-settings-form-grid="" className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {/* Infrastructure status (connection details masked for security) */}
          <div className="card space-y-3 xl:col-span-2">
            <h3 className="text-sm font-semibold text-[var(--color-text)]">Infrastructure</h3>
            <p className="text-xs text-[var(--color-text-muted)]">Connection details are configured via environment variables and masked for security.</p>
            <div className="grid grid-cols-3 gap-3">
              <div className="flex items-center gap-2 bg-[var(--color-bg-card)]/50 rounded px-3 py-2">
                <StoreStatus name="PostgreSQL" connected={config.postgres_connected} />
              </div>
              <div className="flex items-center gap-2 bg-[var(--color-bg-card)]/50 rounded px-3 py-2">
                <StoreStatus name="MongoDB" connected={config.mongo_connected} />
              </div>
              <div className="flex items-center gap-2 bg-[var(--color-bg-card)]/50 rounded px-3 py-2">
                <StoreStatus name="Redis" connected={config.redis_connected} />
              </div>
            </div>
          </div>

          {/* MinIO / S3 (editable) */}
          <div className="card space-y-3">
            <h3 className="text-sm font-semibold text-[var(--color-text)]">Object Storage (MinIO / S3)</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Field label="Backend" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <select id={id} value={form.storage_backend ?? ''} onChange={e => upd('storage_backend', e.target.value)} disabled={!isAdmin}
                      className="w-full bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50">
                      <option value="minio">MinIO</option>
                      <option value="s3">S3</option>
                      <option value="local">Local</option>
                    </select>
                  )}
                </Field>
              </div>
              <div>
                <Field label="Endpoint" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <input id={id} value={form.minio_endpoint ?? ''} onChange={e => upd('minio_endpoint', e.target.value)} disabled={!isAdmin}
                      className="w-full bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50"
                      placeholder="localhost:9000" />
                  )}
                </Field>
              </div>
              <div>
                <Field label="Bucket Name" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <input id={id} value={form.minio_bucket_name ?? ''} onChange={e => upd('minio_bucket_name', e.target.value)} disabled={!isAdmin}
                      className="w-full bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50" />
                  )}
                </Field>
              </div>
              <div className="flex items-end pb-1">
                <label className="flex items-center gap-2 text-sm text-[var(--color-text-secondary)] cursor-pointer">
                  <input type="checkbox" checked={form.minio_use_ssl ?? false} disabled={!isAdmin}
                    onChange={e => upd('minio_use_ssl', e.target.checked)}
                    className="rounded bg-[var(--color-bg-secondary)] border-[var(--color-border-light)]" />
                  Use SSL
                </label>
              </div>
            </div>
          </div>

          {/* ChromaDB (editable) */}
          <div className="card space-y-3">
            <h3 className="text-sm font-semibold text-[var(--color-text)]">ChromaDB (Vector Store)</h3>
            <div className="grid grid-cols-3 gap-3 xl:grid-cols-2">
              <div>
                <Field label="Host" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <input id={id} value={form.chroma_host ?? ''} onChange={e => upd('chroma_host', e.target.value)} disabled={!isAdmin}
                      className="w-full bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50"
                      placeholder="localhost" />
                  )}
                </Field>
              </div>
              <div>
                <Field label="Port" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <input id={id} type="number" min="1" max="65535" value={form.chroma_port ?? 8001} disabled={!isAdmin}
                      onChange={e => upd('chroma_port', parseInt(e.target.value))}
                      className="w-full bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50" />
                  )}
                </Field>
              </div>
              <div>
                {/* W12 SRCH-02: `chroma_collection` is the Collection prefix of every vector collection. */}
                <Field label="Collection prefix" labelClassName="block text-xs text-[var(--color-text-muted)] mb-1">
                  {id => (
                    <input id={id} value={form.chroma_collection ?? ''} disabled={!isAdmin} placeholder={COLLECTION_PREFIX_PLACEHOLDER}
                      onChange={e => { setPrefixRefusal(null); upd('chroma_collection', e.target.value) }}
                      className="w-full max-w-[16ch] bg-[var(--color-bg-card)] border border-[var(--color-border)] text-[var(--color-text)] text-sm rounded px-3 py-2 disabled:opacity-50" />
                  )}
                </Field>
              </div>
            </div>
            <div className="space-y-1" data-collection-prefix="">
              <p className="text-xs text-[var(--color-text-muted)] break-words">{COLLECTION_PREFIX_HELP}</p>
              {config.collection_prefix_note && (
                <p className="text-xs text-[var(--color-text-muted)] break-words">{config.collection_prefix_note}</p>
              )}
              {prefixInUse && <p className="text-xs text-[var(--color-text)]">{prefixInUse}</p>}
              {prefixRefusal && <p className="text-xs text-[var(--ui-danger-ink)] break-words">{prefixRefusal}</p>}
            </div>
          </div>
        </div>

        {isAdmin && (
          <button type="submit" disabled={saving}
            className="btn-primary flex items-center gap-2">
            <Save className="h-4 w-4" /> {saving ? 'Saving…' : 'Save Configuration'}
          </button>
        )}
      </form>

      {isAdmin && <SecretProvidersCard />}
      {/* W25a HYG-04: the suite-membership cutover comparisons. */}
      {isAdmin && <SuiteParityCard />}
      {/* TM-9: what an upgrade left to bring into the newer test management tables. */}
      {isAdmin && <DataUpgradeCard />}
    </div>
  )
}
