/**
 * ConnectedAssistantsCard — "Connected assistants" on Admin › Account › My assistants and on Profile.
 *
 * Each entry is an assistant the reader allowed on the consent page (`/oauth/authorize`): which one, for which project,
 * with which permissions, and when it was last used. Disconnecting one refuses its next request.
 *
 * It follows the session list above it: nothing is requested until the reader asks, and ending one asks once, in place.
 */
import { useState } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'
import { Plug } from 'lucide-react'
import toast from 'react-hot-toast'

import InlineConfirm from '@/components/ui/inPage/InlineConfirm'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { PANEL_TITLE_CLASS } from '@/components/ui/PanelHeader'
import { type ConnectedAssistant, disconnectAssistant, listConnectedAssistants } from '@/services/oauthService'
import { formatCompactDateTime } from '@/utils/formatCompactDateTime'
import { scopeText } from './assistantScopes'

type Shown = 'not-asked' | 'loading' | 'failed' | 'off' | ConnectedAssistant[]

/** `connectTo`: where the reader connects one (My assistants), for the copy of this card that is not on that page. */
export default function ConnectedAssistantsCard({ connectTo }: { connectTo?: string }) {
  const [shown, setShown] = useState<Shown>('not-asked')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [ending, setEnding] = useState<string | null>(null)
  // A link needs the app's router; a place that renders the card without one shows the card without the link.
  const routed = useInRouterContext()

  const load = async () => {
    setShown('loading')
    try {
      setShown(await listConnectedAssistants())
    } catch (caught) {
      const status = (caught as { response?: { status?: number } } | null)?.response?.status
      setShown(status === 404 ? 'off' : 'failed')
    }
  }

  const disconnect = async (assistant: ConnectedAssistant) => {
    setEnding(assistant.id)
    try {
      await disconnectAssistant(assistant.id)
      setShown((current) => (Array.isArray(current) ? current.filter(({ id }) => id !== assistant.id) : current))
      toast.success(`${assistant.client_name} disconnected`)
    } catch {
      toast.error('That assistant could not be disconnected.')
    } finally {
      setEnding(null)
      setConfirming(null)
    }
  }

  return (
    <section className="card flex flex-col gap-3" data-testid="connected-assistants">
      <h2 className={`${PANEL_TITLE_CLASS} flex items-center gap-2`}>
        <Plug className="h-4 w-4 text-[var(--color-text-muted)]" />
        Connected assistants
      </h2>
      <p className="text-sm text-[var(--color-text-muted)]">
        Assistants such as ChatGPT or Claude that you allowed to use a project as you. Disconnecting one stops its next
        request. API keys are separate and are not listed here.
        {connectTo && routed && (
          <>
            {' '}To connect one, open{' '}
            <Link to={connectTo} className="text-[var(--color-accent-ink)] hover:underline">My assistants</Link>.
          </>
        )}
      </p>

      {(shown === 'not-asked' || shown === 'loading' || shown === 'failed') && (
        <div>
          <button
            type="button"
            className="btn-secondary inline-flex items-center gap-1.5"
            onClick={() => void load()}
            disabled={shown === 'loading'}
          >
            {shown === 'loading' && <LoadingSpinner size="sm" />}
            Show connected assistants
          </button>
        </div>
      )}
      {shown === 'failed' && (
        <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">Your connected assistants could not be loaded.</p>
      )}
      {shown === 'off' && (
        <p className="text-sm text-[var(--color-text-muted)]">
          Signing in from an assistant is turned off in this TestLookup. An administrator can turn it on.
        </p>
      )}
      {Array.isArray(shown) && shown.length === 0 && (
        <p className="text-sm text-[var(--color-text-muted)]">No assistant is connected as you.</p>
      )}
      {Array.isArray(shown) && shown.length > 0 && (
        <ul className="flex flex-col divide-y divide-[var(--color-border)]" aria-label="Your connected assistants">
          {shown.map((assistant) => (
            <li key={assistant.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="break-words text-sm text-[var(--color-text)]">
                  {assistant.client_name}{' '}
                  <span className="text-xs text-[var(--color-text-muted)]">
                    ({assistant.client_host ?? 'registered by an administrator'})
                  </span>
                </p>
                <p className="text-xs text-[var(--color-text-muted)]">
                  {assistant.project_name} · {assistant.scopes.map(scopeText).join(', ')}
                </p>
                <p className="text-xs text-[var(--color-text-muted)]">
                  Allowed {formatCompactDateTime(assistant.approved_at)} from{' '}
                  {assistant.client_address ?? 'an address that was not recorded'} · last used{' '}
                  {formatCompactDateTime(assistant.last_used_at)} · ends {formatCompactDateTime(assistant.expires_at)}
                </p>
              </div>
              {confirming === assistant.id ? (
                <InlineConfirm
                  message={<>Disconnect <strong>{assistant.client_name}</strong>? To use it again, connect it again.</>}
                  confirmLabel="Disconnect"
                  cancelLabel="Keep"
                  tone="danger"
                  busy={ending === assistant.id}
                  onConfirm={() => void disconnect(assistant)}
                  onCancel={() => setConfirming(null)}
                />
              ) : (
                <button type="button" className="btn-secondary" onClick={() => setConfirming(assistant.id)}>
                  Disconnect
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
