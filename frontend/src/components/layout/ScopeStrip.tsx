/**
 * The scope strip (issue 993): one line under the top bar that says which
 * project, release, time window and suite the numbers on this page cover.
 *
 * Before it, a reader had to check up to four controls in three places to know
 * what "Pass rate 93%" was 93% OF, and on some pages the release in the top bar
 * was applied and on others silently not. The strip states all four in one
 * place, on every page, and where a page does not apply one of them it says so
 * in words in that slot: a release that is selected but ignored reads "not
 * filtered by release", never the release's name.
 *
 * It learns what a page applies from the route registry (`config/routeScope`),
 * never from the page, and shows the values from the same stores the requests
 * are built from:
 *
 *   project  `projectStore` (the top bar's select);
 *   release  `useReleaseScope()`: the release a request is actually scoped to
 *            (none in All Projects, none when it belongs to another project);
 *   window   what the page's own picker reports it shows (`pageScopeStore`),
 *            else the stored window snapped to the page's options, as the page
 *            itself snaps it;
 *   suite    the address (`?suite=`) where the page keeps it there, else what
 *            the page's suite filter reports.
 *
 * It also keeps project and window in the address (`scopeAddress.ts`).
 *
 * One line, quiet: muted labels, values in the text colour. The line itself
 * (`min-h-8`, the border under it) is `AppLayout`'s, there from the first
 * render, so nothing moves when this chunk or a value arrives; this fills it
 * (28 px of content in its 32) and wraps to a second line only when the page
 * is too narrow for one.
 */
import type { ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { routeDimensions } from '@/config/routeScope'
import { useReleases } from '@/hooks/useReleases'
import { useReleaseScope } from '@/hooks/useReleaseScope'
import { usePageScopeStore } from '@/store/pageScopeStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { snapToAllowed, useTimeWindowStore } from '@/store/timeWindowStore'
import { useScopeAddress } from './scopeAddress'
import { SCOPE_WORDS, windowWords } from './scopeWords'

/** The id the release picker uses for runs no release claims. */
const UNATTRIBUTED = 'unattributed'

function Row({ children }: { children: ReactNode }) {
  return (
    <div
      role="group"
      aria-label="What this page covers"
      className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-0.5 px-6 py-1.5 text-xs text-[var(--color-text-muted)] max-lg:px-4"
    >
      {children}
    </div>
  )
}

/** The quiet dot between two slots. */
const Dot = () => (
  <span aria-hidden="true" className="text-[var(--color-text-faint)]">
    ·
  </span>
)

function Slot({ name, label, applied = true, children }: { name: string; label: string; applied?: boolean; children: ReactNode }) {
  return (
    <span data-scope={name} data-scope-applied={applied} className="inline-flex min-w-0 items-baseline gap-1">
      <span className="flex-shrink-0">{label}:</span>
      <span
        className={`truncate ${applied ? 'max-w-[16rem] text-[var(--color-text)]' : ''}`}
        title={typeof children === 'string' ? children : undefined}
      >
        {children}
      </span>
    </span>
  )
}

/**
 * A release's name, from the top bar's list. Its own component so the list is
 * asked for only while a release is selected: the picker has it cached by then
 * (`cached`: its entry is read as it is, with no request and no poll here).
 */
function ReleaseName({ id }: { id: string }) {
  const { data } = useReleases(undefined, { cached: true })
  return <>{id === UNATTRIBUTED ? 'Unattributed' : data?.items?.find((r) => r.id === id)?.name ?? '…'}</>
}

export default function ScopeStrip() {
  const location = useLocation()
  const dims = routeDimensions(location.pathname)
  useScopeAddress(dims)

  const activeProjectId = useProjectStore((s) => s.activeProjectId)
  const projectName = useProjectStore((s) => s.activeProject?.name)
  const pinned = activeProjectId !== null && activeProjectId !== ALL_PROJECTS_ID

  const releaseId = useReleaseScope()

  const storedDays = useTimeWindowStore((s) => s.days)
  const shownDays = usePageScopeStore((s) => s.windowDays)
  const pageSuite = usePageScopeStore((s) => s.suite)

  const none = !dims || (dims.project === 'none' && dims.release === 'none' && dims.window === 'none' && dims.suite === 'none')
  if (none) {
    return (
      <Row>
        <span data-scope="none">{SCOPE_WORDS.nothing}</span>
      </Row>
    )
  }

  const project =
    dims.project === 'none' ? null : pinned ? projectName ?? '…' : dims.project === 'single' ? SCOPE_WORDS.noProject : SCOPE_WORDS.allProjects

  let release: ReactNode = null
  if (dims.release !== 'none') {
    release =
      releaseId === null ? (
        SCOPE_WORDS.allReleases
      ) : (
        <>
          <ReleaseName id={releaseId} />
          {dims.release === 'part' && `, ${SCOPE_WORDS.releasePart}`}
        </>
      )
  }

  const windowText =
    dims.window === 'shared'
      ? windowWords(shownDays ?? snapToAllowed(storedDays, dims.windowOptions))
      : dims.window === 'own'
        ? SCOPE_WORDS.ownWindow
        : null

  const suite =
    dims.suite === 'address'
      ? new URLSearchParams(location.search).get('suite') || SCOPE_WORDS.allSuites
      : dims.suite === 'local'
        ? pageSuite || SCOPE_WORDS.allSuites
        : dims.suite === 'page'
          ? SCOPE_WORDS.ownSuite
          : null

  return (
    <Row>
      <Slot name="project" label="Project" applied={project !== null}>
        {project ?? SCOPE_WORDS.notApplied}
      </Slot>
      <Dot />
      <Slot name="release" label="Release" applied={release !== null}>
        {release ?? SCOPE_WORDS.releaseNotApplied}
      </Slot>
      <Dot />
      <Slot name="window" label="Window" applied={windowText !== null && dims.window === 'shared'}>
        {windowText ?? SCOPE_WORDS.notApplied}
      </Slot>
      <Dot />
      <Slot name="suite" label="Suite" applied={suite !== null && dims.suite !== 'page'}>
        {suite ?? SCOPE_WORDS.notApplied}
      </Slot>
    </Row>
  )
}
