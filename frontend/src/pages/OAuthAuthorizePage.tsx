/**
 * `/oauth/authorize`: an assistant (ChatGPT, Claude) asks to connect as the signed-in person.
 *
 * The assistant sends the browser here. The API checks the request and says what to show; the person picks one project,
 * chooses the permissions, and allows or refuses; the API answers with the address to send the browser back to.
 * Nothing is approved without a click, and an account with two-factor authentication also enters a fresh code.
 *
 * The page stands alone, without the app's navigation: it is one question.
 */
import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'

import { SCOPE_TEXT, scopeText } from '@/components/account/assistantScopes'
import AppLogo from '@/components/ui/AppLogo'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import { serverReason } from '@/services/apiErrors'
import { type ConsentDetails, decideAuthorization, reviewAuthorization } from '@/services/oauthService'
import { useAuthStore } from '@/store/authStore'
import {
  type AuthorizationRequest,
  isAnswerAddress,
  keptSearch,
  leaveFor,
  readAuthorizationRequest,
} from '@/utils/oauthRequest'

const READ = 'project:read'
const INPUT =
  'mt-1 block w-full rounded border border-[var(--color-border)] bg-[var(--color-bg-input)] px-3 py-2 text-sm text-[var(--color-text)]'

type Refusal = { status?: number; reason?: string }

const refusalOf = (caught: unknown): Refusal => ({
  status: (caught as { response?: { status?: number } } | null)?.response?.status,
  reason: serverReason(caught),
})

function Shell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--color-bg)] px-4 py-8">
      <main className="card w-full max-w-xl space-y-5 p-6" data-oauth-authorize="">
        <div className="flex justify-center"><AppLogo /></div>
        {children}
      </main>
    </div>
  )
}

function DeadEnd({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Shell>
      <div role="alert" className="space-y-2 text-center">
        <h2 className="text-lg font-semibold text-[var(--color-text)]">{title}</h2>
        <p className="text-sm text-[var(--color-text-secondary)]">{children}</p>
      </div>
    </Shell>
  )
}

function Waiting({ children }: { children: ReactNode }) {
  return (
    <Shell>
      <div role="status" className="flex items-center justify-center gap-2 text-sm text-[var(--color-text-muted)]">
        <LoadingSpinner size="sm" /> {children}
      </div>
    </Shell>
  )
}

export default function OAuthAuthorizePage() {
  const { search } = useLocation()
  const request = readAuthorizationRequest(search || keptSearch())
  if (!request) {
    return (
      <DeadEnd title="Nothing to approve here">
        An assistant opens this page when you connect it to TestLookup. Start from the assistant&apos;s own settings.
      </DeadEnd>
    )
  }
  // A new request is a new page: no project, permission or code is carried over from the one before.
  return <Request key={JSON.stringify(request)} request={request} />
}

function Request({ request }: { request: AuthorizationRequest }) {
  const [consent, setConsent] = useState<ConsentDetails | null>(null)
  const [failure, setFailure] = useState<{ cause: unknown } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [leaving, setLeaving] = useState(false)
  // One object per request (the parent keys on its content), so the effect runs once per attempt.
  const [asked] = useState(request)

  const leave = useCallback((address: string | null | undefined) => {
    if (!isAnswerAddress(address)) {
      setFailure({ cause: new Error('The answer had no usable address.') })
      return
    }
    setLeaving(true)
    leaveFor(address)
  }, [])

  useEffect(() => {
    let active = true
    reviewAuthorization(asked).then(
      (review) => {
        if (!active) return
        if (review.consent) setConsent(review.consent)
        else leave(review.redirect_to)
      },
      (caught: unknown) => { if (active) setFailure({ cause: caught }) },
    )
    return () => { active = false }
  }, [asked, attempt, leave])

  if (leaving) return <Waiting>Going back to {consent?.client_name ?? 'the assistant'}…</Waiting>

  if (failure) {
    const { status, reason } = refusalOf(failure.cause)
    if (status === 404) {
      return (
        <DeadEnd title="Connecting assistants is turned off">
          This TestLookup does not let assistants sign people in. An administrator can turn it on.
        </DeadEnd>
      )
    }
    // The API said what is wrong with the request itself: trying again would get the same answer.
    if (reason && status !== undefined && status < 500) return <DeadEnd title="This assistant cannot be connected">{reason}</DeadEnd>
    return (
      <Shell>
        <DataUnavailable
          error={failure.cause}
          onRetry={() => { setFailure(null); setAttempt((count) => count + 1) }}
        />
        {reason ? <p className="text-center text-sm text-[var(--color-text-secondary)]">{reason}</p> : null}
      </Shell>
    )
  }
  if (!consent) return <Waiting>Checking who is asking…</Waiting>
  return <Consent request={asked} consent={consent} onAnswered={leave} />
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="font-medium text-[var(--color-text-secondary)]">{label}</dt>
      <dd className="min-w-0 break-words text-[var(--color-text)]">{children}</dd>
    </>
  )
}

function Consent({ request, consent, onAnswered }: {
  request: AuthorizationRequest
  consent: ConsentDetails
  onAnswered: (address: string) => void
}) {
  const signOut = useAuthStore((state) => state.logoutServer)
  const projectField = useId()
  const codeField = useId()
  const [projectId, setProjectId] = useState(consent.projects.length === 1 ? consent.projects[0].id : '')
  const [extra, setExtra] = useState<string[]>([])
  const [code, setCode] = useState('')
  const [withRecoveryCode, setWithRecoveryCode] = useState(false)
  const [busy, setBusy] = useState<'approved' | 'refused' | null>(null)
  const [error, setError] = useState<string | null>(null)

  const optional = consent.scopes.filter((scope) => scope !== READ && scope in SCOPE_TEXT)
  const missing = !projectId || (consent.mfa_required && !code.trim())

  const answer = async (decision: 'approved' | 'refused') => {
    setBusy(decision)
    setError(null)
    try {
      const factor = !consent.mfa_required ? {} : withRecoveryCode ? { recovery_code: code.trim() } : { mfa_code: code.trim() }
      const { redirect_to } = await decideAuthorization(
        request,
        decision === 'refused' ? { decision } : { decision, project_id: projectId, scopes: [READ, ...extra], ...factor },
      )
      onAnswered(redirect_to)
    } catch (caught) {
      setError(refusalOf(caught).reason ?? 'TestLookup did not answer. Nothing was approved. Try again.')
      setCode('')
      setBusy(null)
    }
  }

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!missing && !busy) void answer('approved')
  }

  return (
    <Shell>
      <h2 className="text-center text-xl font-semibold text-[var(--color-text)]">
        Connect {consent.client_name} to TestLookup
      </h2>

      <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[9rem_1fr]">
        <Fact label="Application">
          {consent.client_name}{' '}
          <span className="text-[var(--color-text-muted)]">
            ({consent.client_host ?? 'registered by an administrator'})
          </span>
        </Fact>
        <Fact label="Sends you back to">{consent.redirect_host}</Fact>
        <Fact label="MCP server">{consent.resource}</Fact>
        <Fact label="Your account">
          {consent.account_name ? `${consent.account_name}, ` : ''}{consent.account}{' '}
          <button type="button" className="underline text-[var(--color-text-muted)]" onClick={() => void signOut()}>
            Use another account
          </button>
        </Fact>
      </dl>

      <div className="flex gap-2 rounded border border-[var(--ui-warning-bd)] bg-[var(--ui-warning-bg)] p-3 text-sm text-[var(--ui-warning-ink)]">
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
        <div className="space-y-1">
          <p>
            Continue only if you started this yourself from {consent.client_name}. If a link from someone else brought you
            here, choose Refuse.
          </p>
          {consent.redirect_is_loopback ? (
            <p>
              The answer goes to a program on this computer. TestLookup cannot tell which program asked: any program
              running here could have opened this page.
            </p>
          ) : null}
        </div>
      </div>

      <form className="space-y-5" onSubmit={submit}>
        {consent.projects.length === 0 ? (
          <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">
            You are not a member of any project, so there is nothing to connect. Ask a QA lead to add you to one.
          </p>
        ) : (
          <div>
            <label htmlFor={projectField} className="text-sm font-medium text-[var(--color-text)]">Project</label>
            <select
              id={projectField}
              className={INPUT}
              value={projectId}
              onChange={(event) => setProjectId(event.target.value)}
              disabled={busy !== null}
            >
              {consent.projects.length > 1 ? <option value="">Choose one project</option> : null}
              {consent.projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
            <p className="mt-1 text-xs text-[var(--color-text-muted)]">
              The connection works for this project only. Connect again for another one.
            </p>
          </div>
        )}

        <fieldset className="space-y-2 text-sm text-[var(--color-text)]" disabled={busy !== null}>
          <legend className="font-medium">{consent.client_name} may</legend>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked disabled readOnly /> {scopeText(READ)}
          </label>
          {optional.map((scope) => (
            <label key={scope} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={extra.includes(scope)}
                onChange={(event) => setExtra((current) =>
                  event.target.checked ? [...current, scope] : current.filter((other) => other !== scope))}
              />
              {scopeText(scope)}
            </label>
          ))}
          <p className="text-xs text-[var(--color-text-muted)]">It can never do more than you can yourself.</p>
        </fieldset>

        <div className="space-y-2 text-sm text-[var(--color-text-secondary)]">
          <p>
            What it reads leaves your network and goes to the company that runs {consent.client_name}: test names, error
            messages, stack traces, failure analysis, and the names of people who own a failure.
          </p>
          <p>
            The connection ends after {consent.access_ends_after_days} days. End it sooner in Settings, Profile, Connected
            assistants.
          </p>
        </div>

        {consent.mfa_required ? (
          <div>
            <label htmlFor={codeField} className="text-sm font-medium text-[var(--color-text)]">
              {withRecoveryCode ? 'Recovery code' : 'Authenticator code'}
            </label>
            <input
              id={codeField}
              className={`${INPUT} max-w-xs font-mono`}
              value={code}
              onChange={(event) => setCode(event.target.value)}
              inputMode={withRecoveryCode ? 'text' : 'numeric'}
              autoComplete="one-time-code"
              maxLength={withRecoveryCode ? 64 : 12}
              disabled={busy !== null}
            />
            <button
              type="button"
              className="mt-1 text-xs underline text-[var(--color-text-muted)]"
              onClick={() => { setWithRecoveryCode((current) => !current); setCode('') }}
            >
              {withRecoveryCode ? 'Use your authenticator app' : 'Use a recovery code'}
            </button>
          </div>
        ) : null}

        {error ? <p role="alert" className="text-sm text-[var(--ui-danger-ink)]">{error}</p> : null}

        <div className="flex justify-end gap-3">
          <button type="button" className="btn-secondary" disabled={busy !== null} onClick={() => void answer('refused')}>
            Refuse
          </button>
          <button type="submit" className="btn-primary inline-flex items-center gap-1.5" disabled={missing || busy !== null}>
            {busy === 'approved' ? <LoadingSpinner size="sm" /> : null}
            Allow
          </button>
        </div>
      </form>
    </Shell>
  )
}
