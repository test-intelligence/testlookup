import { Link } from 'react-router-dom'
import useSWR from 'swr'
import toast from 'react-hot-toast'
import { ArrowRight, Compass, X } from 'lucide-react'
import ScopedLink from '@/components/ui/ScopedLink'
import { getData } from '@/services/http'
import { FIRST_SIGN_IN_ORIENTATION, type UIDismissalList } from '@/services/uiDismissalService'
import { dismissUIPrompt } from '@/hooks/useUIDismissals'
import { useAuthStore } from '@/store/authStore'
import { usePermissions } from '@/hooks/usePermissions'
import { ORIENTATION, isOrientationDismissedHere, rememberOrientationDismissed } from './roleOrientation'

/** The SWR key `useUIDismissals` reads under, so the two share one answer. */
const DISMISSALS_KEY = '/api/v1/auth/me/dismissals'

/**
 * First-sign-in orientation on Home (issue 987): three pages for the person's
 * role and the way to Help → Getting started. For someone who joins a
 * deployment that already has data, where the no-runs first-run guide never
 * shows.
 *
 * Dismissal is per user and kept on the server, the mechanism of the retention
 * prompt (`/api/v1/auth/me/dismissals`): the card does not come back on a
 * second machine. A browser that already knows the answer skips the read, so
 * Home asks nothing more once the card is closed. Nothing is drawn until the
 * server has answered, and a failed read draws nothing and raises no toast.
 */
export default function RoleOrientationCard() {
  const userId = useAuthStore((s) => s.user?.id) ?? null
  const { role } = usePermissions()
  const knownHere = isOrientationDismissedHere(userId)
  const { data, mutate } = useSWR<UIDismissalList>(
    userId && !knownHere ? DISMISSALS_KEY : null,
    async () => {
      const answer = await getData<UIDismissalList>(DISMISSALS_KEY, { suppressToast: true })
      // Dismissed on another machine: note it here, so the next load of Home does not ask.
      // Only the server's own answer is noted, never the optimistic one below.
      if (answer.dismissed?.includes(FIRST_SIGN_IN_ORIENTATION)) rememberOrientationDismissed(userId)
      return answer
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  )
  const dismissedOnServer = data?.dismissed?.includes(FIRST_SIGN_IN_ORIENTATION) ?? false

  // Drawn only on a well-formed answer: a failed or malformed read is not "never dismissed".
  if (!userId || knownHere || !Array.isArray(data?.dismissed) || dismissedOnServer) return null

  const orientation = ORIENTATION[role]

  const handleDismiss = () => {
    // Optimistic, as the retention prompt does it: the card goes at once and
    // comes back, with a toast, if the server did not take the dismissal.
    mutate(
      async () => {
        const saved = await dismissUIPrompt(FIRST_SIGN_IN_ORIENTATION)
        rememberOrientationDismissed(userId)
        return saved
      },
      {
        optimisticData: { dismissed: [...(data?.dismissed ?? []), FIRST_SIGN_IN_ORIENTATION] },
        rollbackOnError: true,
      },
    ).catch(() => toast.error('Could not save your preference'))
  }

  return (
    <section
      aria-label="Where to start"
      className="card relative border border-[var(--color-border)]"
      data-testid="role-orientation-card"
    >
      <button
        type="button"
        onClick={handleDismiss}
        aria-label="Dismiss where to start"
        title="Dismiss"
        className="absolute top-3 right-3 text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
      >
        <X className="h-4 w-4" />
      </button>

      <div className="flex items-center gap-3 pr-8">
        <div className="p-2 rounded-xl bg-[var(--color-accent-muted)] text-[var(--color-accent-ink)]">
          <Compass className="h-5 w-5" />
        </div>
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-[var(--color-text)]">Where to start as {orientation.roleName}</h2>
          <span className="block text-sm text-[var(--color-text-muted)]">
            Three pages your role uses first. Close this card when you know your way around.
          </span>
        </div>
      </div>

      <ul className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
        {orientation.links.map((link) => (
          <li key={link.to} className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] px-3 py-2.5">
            <ScopedLink
              to={link.to}
              className="inline-flex items-center gap-1.5 text-sm font-medium text-[var(--color-accent-ink)] hover:underline"
            >
              {link.label} <ArrowRight className="h-3.5 w-3.5" />
            </ScopedLink>
            <span className="mt-0.5 block text-xs text-[var(--color-text-muted)]">{link.what}</span>
          </li>
        ))}
      </ul>

      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-[var(--color-text-muted)]">
        <span>
          New to TestLookup?{' '}
          <Link to="/getting-started" className="text-[var(--color-accent-ink)] hover:underline">
            Help → Getting started
          </Link>{' '}
          has the setup steps.
        </span>
        <span>
          Guide for your role:{' '}
          <Link to={orientation.guide.to} className="text-[var(--color-accent-ink)] hover:underline">
            {orientation.guide.label}
          </Link>
        </span>
      </div>
    </section>
  )
}
