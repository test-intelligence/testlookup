/**
 * Issue 992: one verdict vocabulary on every page. A release verdict is stored as `GO`, `CONDITIONAL_GO` or
 * `NO_GO`; every page prints Go / Conditional / No-Go (`components/ui/statusVocabulary.ts`), never the stored
 * value and never a second set of words (the override buttons said Hold / Approve with conditions / Approve).
 *
 * Three checks:
 *   1. the words: every helper a page prints a verdict through answers with the three words;
 *   2. the components: each verdict component, drawn with each stored value, shows the word and no stored value;
 *   3. the pages: no page or component source prints a verdict field as it came from the API, and none
 *      carries a verdict word in capitals. The patterns have positive controls, so a scan that matched nothing
 *      would fail here before it could pass there.
 */
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import DecisionChip from '@/components/ui/DecisionChip'
import StatusBanner, { BANNER_STATES } from '@/components/ui/StatusBanner'
import { DECISION_LABEL, decisionLabel } from '@/components/ui/statusVocabulary'
import GateBadge from '@/components/releases/GateBadge'
import { verdictWord as releaseVerdictWord } from '@/components/releases/gateCopy'
import { gateWords } from '@/components/releaseGate/ReleaseVerdictStrip'
import { aiChangeText, verdictWord as analysisVerdictWord } from '@/components/ai/aiDigestDiff.model'
import { policyWordsIn } from '@/content/labels'
import { expectNoStoredValues } from '@/test/storedValues'

const STORED = [
  ['GO', 'Go'],
  ['CONDITIONAL_GO', 'Conditional'],
  ['NO_GO', 'No-Go'],
] as const

const WORDS = ['Go', 'Conditional', 'No-Go']

describe('the one verdict vocabulary', () => {
  it('has exactly three words', () => {
    expect(Object.values(DECISION_LABEL)).toEqual(WORDS)
  })

  it.each(STORED)('%s reads "%s" through every helper a page prints a verdict with', (stored, word) => {
    expect(decisionLabel(stored)).toBe(word)
    expect(releaseVerdictWord(stored)).toBe(word)
    expect(analysisVerdictWord(stored)).toBe(word)
    expect(gateWords({ verdict: stored } as Parameters<typeof gateWords>[0])).toBe(word)
    expect(policyWordsIn(`forces ${stored}`)).toBe(`forces ${word}`)
  })

  it.each([
    ['NO-GO', 'No-Go'], ['NOGO', 'No-Go'], ['no_go', 'No-Go'], ['CONDITIONAL', 'Conditional'], ['conditional_go', 'Conditional'], ['go', 'Go'],
  ])('the spelling %s reads "%s"', (spelling, word) => {
    expect(decisionLabel(spelling)).toBe(word)
  })

  it('the page banner\'s three decisions are the same words', () => {
    expect([BANNER_STATES.go.word, BANNER_STATES.conditional.word, BANNER_STATES.no_go.word]).toEqual(WORDS)
  })

  it('the server\'s "Verdict GO -> NO_GO" line is reworded; a line that names a person\'s own text is not', () => {
    expect(aiChangeText('Verdict GO -> NO_GO (risk 35 -> 72)')).toBe('Verdict Go -> No-Go (risk 35 -> 72)')
    expect(aiChangeText('Verdict CONDITIONAL_GO (unchanged)')).toBe('Verdict Conditional (unchanged)')
    expect(aiChangeText('New root cause: GO button missing on checkout (4 tests)')).toBe('New root cause: GO button missing on checkout (4 tests)')
  })
})

describe('the verdict components', () => {
  it.each(STORED)('a stored %s is drawn as "%s" by the chip, the badge and the banner', (stored, word) => {
    const key = stored === 'GO' ? 'go' : stored === 'NO_GO' ? 'no_go' : 'conditional'
    const { container } = render(
      <div>
        <p data-case="chip"><DecisionChip decision={stored} /></p>
        <p data-case="badge"><GateBadge decision={key} /></p>
        <div data-case="banner"><StatusBanner state={key} title="release status" facts={[]} /></div>
      </div>,
    )
    for (const name of ['chip', 'badge', 'banner']) {
      expect(container.querySelector(`[data-case="${name}"]`)?.textContent, name).toContain(word)
    }
    expectNoStoredValues(container, { minText: 10 })
    expect(container.textContent).not.toMatch(/NO_GO|CONDITIONAL_GO|\bGO\b|\bNO GO\b|\bHold\b/)
  })
})

// ── The pages ───────────────────────────────────────────────────────────────────────────────────────────────

const SOURCES = import.meta.glob('/src/**/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

const scanned = Object.entries(SOURCES).filter(([path]) => !/\.test\.tsx$|\/pages\/dev\/|\/src\/test\//.test(path))

/** A verdict field printed as it came: `{decision.recommendation}`, `{x.verdict ?? '—'}`, `${result.verdict}`. */
const RAW_FIELD = /(?<![=\w])\{\s*[\w.?!]*\.(?:recommendation|original_recommendation|simulated_recommendation|before_recommendation|after_recommendation|release_verdict|eval_verdict|verdict)\s*(?:\?\?[^{}]*)?\}/
/** A verdict word in capitals, or the retired override words, as text or as a label. */
const CAPITALS = />\s*(?:NO GO|NO-GO|NO_GO|CONDITIONAL GO|CONDITIONAL_GO|GO|HOLD)\s*<|\b(?:label|word|text|title|headline)\s*:\s*['"](?:GO|NO GO|NO-GO|NO_GO|CONDITIONAL GO|CONDITIONAL_GO|HOLD|Hold|Approve with conditions|Apply Override)['"]/

/** Fields named `verdict` that are not a release verdict, each read in its file: the reason is beside it. */
const NOT_A_RELEASE_VERDICT: readonly string[] = []

function offenders(pattern: RegExp): string[] {
  const found: string[] = []
  for (const [path, source] of scanned) {
    source.split('\n').forEach((line, index) => {
      const code = line.trim()
      if (code.startsWith('//') || code.startsWith('*') || code.startsWith('/*')) return
      const where = `${path}:${index + 1}`
      if (pattern.test(line) && !NOT_A_RELEASE_VERDICT.includes(where)) found.push(`${where}  ${code.slice(0, 120)}`)
    })
  }
  return found
}

describe('no page prints a stored verdict value', () => {
  it('the scan reads the pages (it is not vacuous)', () => {
    expect(scanned.length).toBeGreaterThan(300)
    for (const page of ['ReleaseGatePage', 'RunIntelligencePage', 'ReleasesPage', 'RunsPage', 'OverviewPage', 'PolicyEditorPage']) {
      expect(scanned.some(([path]) => path.endsWith(`/src/pages/${page}.tsx`)), page).toBe(true)
    }
  })

  it.each([
    ['a field in markup', '<strong>{decision.recommendation}</strong>'],
    ['a field with a fallback', "<span>{side.release_verdict ?? '—'}</span>"],
    ['a field in a sentence', 'Original recommendation: {decision.original_recommendation}'],
    ['a field in a template', 'toast.success(`Evaluation ${result.verdict}: done`)'],
  ])('positive control: %s is caught', (_what, line) => {
    expect(RAW_FIELD.test(line)).toBe(true)
  })

  it.each([
    ['a field handed to the verdict component', '<DecisionChip decision={verdict.recommendation} />'],
    ['a field put through the vocabulary', '{decisionLabel(decision.original_recommendation)}'],
    ['a data attribute', '<span data-verdict={result.verdict}>'],
  ])('negative control: %s is not', (_what, line) => {
    expect(RAW_FIELD.test(line)).toBe(false)
  })

  it.each([
    ['capitals in markup', '<span>NO GO</span>'],
    ['a capital label', "PENDING: { label: 'NO_GO', colour }"],
    ['the retired override word', "{ value: 'NO_GO', label: 'Hold' }"],
    ['the retired submit button', "{ label: 'Apply Override' }"],
  ])('positive control: %s is caught', (_what, line) => {
    expect(CAPITALS.test(line)).toBe(true)
  })

  it('no page or component prints a verdict field as it came from the API', () => {
    expect(offenders(RAW_FIELD)).toEqual([])
  })

  it('no page or component carries a verdict word in capitals, or the retired override words', () => {
    expect(offenders(CAPITALS)).toEqual([])
  })
})
