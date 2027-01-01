/**
 * W13 TCL-03: the copy of the Cases tab's health banner and of the Insights'
 * component lines, over the SERVER's library health
 * (`GET /test-management/health`). The page computes none of these numbers:
 * the 200-row roll and its synthesis are gone; this module only words them.
 *
 * Absence is not health: no project, a read in flight, a failed read and an
 * unmeasured library each say what they are, never `0`.
 */
import type { BannerState } from '@/components/ui/StatusBanner'
import { healthBand, scoreBandName, type ScoreBand } from '@/components/charts/scoreScale'
import type { LibraryHealth, LibraryHealthComponent } from '@/types/test-library'

/** = the server's `HEALTH_NEEDS_PROJECT_SENTENCE` (All Projects asks nothing). */
export const HEALTH_NEEDS_PROJECT_TEXT = 'Choose a project: library health is per project.'
export const HEALTH_LOAD_ERROR_TEXT = 'Could not load library health.'
/** The banner's title while the library holds no authored case (the server's `measured: false`). */
export const LIBRARY_EMPTY_TITLE = 'No authored test cases yet'
export const HEALTH_LOADING_TITLE = 'Library health'
export const NOT_MEASURED_TEXT = 'not measured'
/** = the server's `STRATEGY_GAP_TITLES` for the two in-place lists. */
export const FLAKY_ACTIVE_TITLE = 'Flaky and active'
export const NO_OWNER_TITLE = 'No owner'

/**
 * D-65: the server's fourth tag (`HEALTH_TAG_GETTING_STARTED`): fewer than
 * ten cases is too small a library to rate, so no verdict yet.
 */
export const GETTING_STARTED_TAG = 'Getting started'
/** = the server's `HEALTH_GETTING_STARTED_SENTENCE`, without its full stop. */
export const GETTING_STARTED_TEXT = 'Not enough cases to rate yet'

/**
 * Issue 992: library health is banded like every other health score (`scoreScale.ts`: higher is better, edges
 * 33 and 66, the bands named Blocked / At risk / Healthy). It had its own edges (85 / 70) and its own words, so
 * an 80 read "Needs attention" here and "Healthy" on every other page, and "At risk" named its LOW band.
 *
 * The band is read from the SCORE through the shared scale, so the word and the colour cannot differ from the
 * other pages'. The server bands the same score with the same edges (`core/score_scale.py`; a test on each side
 * reads the other's file), so its `tag` says the same word; the tag still decides the fourth state, "Getting
 * started", which is not a band.
 */
const BAND_STATE: Record<ScoreBand, BannerState> = { good: 'ok', warn: 'warn', bad: 'fail' }

export interface LibraryBand {
  /** `good` from 66, `warn` from 33, else `bad`: the shared health bands. */
  band: ScoreBand
  /** The band's name on the shared scale: "Healthy", "At risk" or "Blocked". */
  name: string
  /** The banner state that paints it. */
  state: BannerState
}

/** The band of a rated library, or null (not measured, or too small to rate). */
export function libraryBand(health: LibraryHealth | undefined): LibraryBand | null {
  if (!health?.measured || health.score == null || !health.tag || health.tag === GETTING_STARTED_TAG) return null
  const band = healthBand(health.score)
  return { band, name: scoreBandName(health.score, 'health'), state: BAND_STATE[band] }
}

export interface HealthBanner {
  state: BannerState
  /** The band's name in the pill ("BLOCKED", not the state's "Failing"); none while pending. */
  pillLabel?: string
  title: string
  /**
   * The answer to read the four facts from, or null (no facts: never zeros).
   * The page words the facts itself (`label: authoredTotal === 1 ? 'Case' :
   * 'Cases'`, pinned in its source by `TestManagementPage.refresh.test.ts`).
   */
  factsFrom: LibraryHealth | null
}

export interface HealthReadState {
  projectId: string | null
  health: LibraryHealth | undefined
  error?: unknown
}

/** One component by key (`automation`, `stale_drafts`, `review_freshness`, `retired_in_open_plans`). */
export function healthComponent(health: LibraryHealth | undefined, key: string): LibraryHealthComponent | undefined {
  return health?.components.find((c) => c.key === key)
}

/**
 * The automated share as the banner and the Automated stat print it ("33%"), or `not measured`.
 * D-65: the component's `value` is progress to the target, so the share is its numerator over its
 * denominator (automated of total cases), never the score.
 */
export function automatedPctText(health: LibraryHealth | undefined): string {
  const c = healthComponent(health, 'automation')
  if (!c?.measured || c.numerator == null || !c.denominator) return NOT_MEASURED_TEXT
  return `${Math.round((c.numerator / c.denominator) * 100)}%`
}

/**
 * The banner: `pending` with no facts while there is no answer (no project,
 * loading, failed) or nothing to grade; else the server's score in its shared
 * band, and four facts read straight from the answer.
 */
export function bannerFor({ projectId, health, error }: HealthReadState): HealthBanner {
  if (!projectId) return { state: 'pending', title: HEALTH_NEEDS_PROJECT_TEXT, factsFrom: null }
  if (!health) {
    return { state: 'pending', title: error ? HEALTH_LOAD_ERROR_TEXT : HEALTH_LOADING_TITLE, factsFrom: null }
  }
  if (!health.measured || health.score == null || !health.tag) {
    return { state: 'pending', title: LIBRARY_EMPTY_TITLE, factsFrom: null }
  }
  if (health.tag === GETTING_STARTED_TAG) {
    // D-65: the facts are real; the verdict waits for a bigger library.
    return {
      state: 'pending',
      pillLabel: GETTING_STARTED_TAG.toUpperCase(),
      title: `Library health: ${GETTING_STARTED_TEXT.toLowerCase()}`,
      factsFrom: health,
    }
  }
  const band = libraryBand(health)
  return {
    state: band?.state ?? 'pending',
    pillLabel: (band?.name ?? health.tag).toUpperCase(),
    title: `Library health ${health.score}/100`,
    factsFrom: health,
  }
}

/**
 * One Insights line per component: its label, its rounded value and the
 * server's sentence with both numbers ("Automated 38 · 13 of 34 cases
 * automated (target 60 %)"); an unmeasured one says so.
 */
export function componentLine(c: LibraryHealthComponent): string {
  if (!c.measured || c.value == null) return `${c.label} · ${NOT_MEASURED_TEXT}`
  return `${c.label} ${Math.round(c.value)} · ${c.detail}`
}
