/**
 * A release shows two pass rates and they are different numbers (issue 992: three figures were all labelled
 * "PASS RATE" and a release manager could not tell which one the gate uses).
 *
 *  - THE HEADLINE, the one the release gate decides with: each distinct test counts once, by its latest result
 *    in the release (`release_rollup_service`: `latest_by_test`). It is on the release's card and in the gate
 *    panel, under the same name both times.
 *  - ALL EXECUTIONS: every execution in every linked run counts, a re-run test several times. The figure is the
 *    average of the linked runs' pass rates (`release_service`: `AVG(tr.pass_rate)`). It is in the metrics
 *    strip beside the execution counts, and it never carries the bare label "Pass rate".
 */
export const PASS_RATE_HEADLINE_LABEL = 'Pass rate'
export const PASS_RATE_POPULATION = 'latest result per test'
export const ALL_EXECUTIONS_LABEL = 'All executions'
export const ALL_EXECUTIONS_NOTE = 'pass rate, averaged over the linked runs'
