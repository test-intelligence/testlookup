/**
 * Wording for the summary report's flaky KPI — BUG-007.
 *
 * A user read **"Flaky 0"** on the summary report beside a flaky test on Flaky
 * Coach and reasonably called it a contradiction. Both numbers were right under
 * their own rule and neither rule was on screen: Flaky Coach needs 3 runs in 30
 * days, this count needs 5 of a test's last 10 plus a failure ratio inside
 * 10-90%. Measured live on 2026-09-21, the two disagreed on 2 of 5 projects.
 *
 * Separate from `SummaryReportPage.tsx` because exporting helpers alongside a
 * component breaks React fast refresh (`react-refresh/only-export-components`)
 * — the same reason `components/layout/settingsRoutes.ts` sits beside its
 * component rather than inside it.
 */
import type { FlakyCountCriteria } from '@/types/summaryReport'

/**
 * Spell out every condition the count applied.
 *
 * The numbers come from the payload and are never written here as literals.
 * This count also feeds the release gate's flaky hard cap, so a sentence that
 * hardcoded "5 runs" would keep saying so after the gate moved — stating the
 * old rule confidently is worse than stating none.
 */
export function flakyCriteriaSentence(c?: FlakyCountCriteria): string | undefined {
  if (!c) return undefined
  const lo = Math.round(c.min_failure_ratio * 100)
  const hi = Math.round(c.max_failure_ratio * 100)
  return (
    `Project history across all releases, limited to selected suites; not limited to this report's time window. ` +
    `Counted over each test's last ${c.window_runs} runs. A test qualifies with ` +
    `at least ${c.min_runs} of them, a failure rate between ${lo}% and ${hi}%, ` +
    `and at least ${c.min_flips} pass/fail flips. Tests with less history are ` +
    `not judged either way — Flaky Coach applies a looser rule and may list ` +
    `flaky tests this figure excludes.`
  )
}

/**
 * This count uses project history, not the selected report window. Never divide it by the window cohort.
 *
 * Ignore the legacy percentage so older cached payloads also state the correct scope.
 */
export function flakySubtitle(
  _ratePct: number | null | undefined,
  criteria: FlakyCountCriteria | undefined,
  count: number | null | undefined,
): string {
  if (count === 0 && criteria) {
    // "0% of total" restates the zero; it does not explain it.
    return `history, all releases: none met the ${criteria.min_runs}-run threshold`
  }
  return criteria ? `history, all releases: each test's last ${criteria.window_runs} runs` : 'Project history, all releases; not limited to this window'
}
