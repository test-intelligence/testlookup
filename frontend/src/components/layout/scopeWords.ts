/**
 * The scope strip's words (issue 993), apart from the component so tests and
 * browser specs can pin them.
 */

/** The words for a dimension the page does not apply. Tests and specs pin these. */
export const SCOPE_WORDS = {
  /** The issue's own phrase: "Every page either applies the release or shows 'not filtered by release'". */
  releaseNotApplied: 'not filtered by release',
  releasePart: 'parts of this page only',
  notApplied: 'not used on this page',
  ownWindow: 'set on this page',
  ownSuite: 'the suite on this page',
  allProjects: 'All projects',
  noProject: 'none selected',
  allReleases: 'All releases',
  allSuites: 'All suites',
  /** A page that applies none of the four. */
  nothing: 'This page is not filtered by release, project, time window or suite.',
} as const

/** "Last 24 hours" for one day, else "Last <n> days". */
export function windowWords(days: number): string {
  return days === 1 ? 'Last 24 hours' : `Last ${days} days`
}
