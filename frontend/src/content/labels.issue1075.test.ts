/**
 * Issue 1075: the label helpers behind the four places PR 1003 and the issue 998 follow-up left: failure
 * categories in a test's analysis history, the triage evidence panel, the decision trail's pills, and a run
 * comparison's stored summary. Each is held to the one label map: a stored value in, the page's words out.
 */
import { describe, expect, it } from 'vitest'
import { FAILURE_CATEGORIES } from '@/types/agentInvoke'
import { ALL_ROLES } from '@/types/permissions'
import {
  ENGINE_NAME,
  ROLE_INFO,
  classificationSourceLabel,
  engineWordsIn,
  failureCategoryLabel,
  failureCategoryText,
  storedChangeLine,
  trailChoiceLabel,
  verdictWordsIn,
  workflowTypeLabel,
} from './labels'

describe('failureCategoryText', () => {
  it('every stored category reads as its label, never as stored', () => {
    expect(FAILURE_CATEGORIES.length).toBeGreaterThan(3)
    for (const category of FAILURE_CATEGORIES) {
      expect(failureCategoryText(category)).toBe(failureCategoryLabel(category))
      expect(failureCategoryText(category)).not.toBe(category)
      expect(failureCategoryText(category)).not.toMatch(/_|^[A-Z]{2}/)
    }
    expect(failureCategoryText('PRODUCT_BUG')).toBe('Product bug')
    expect(failureCategoryText('AUTOMATION_DEFECT')).toBe('Automation defect')
  })

  it('no category reads "Uncategorized", not "Unknown" and not the stored null', () => {
    expect(failureCategoryText(null)).toBe('Uncategorized')
    expect(failureCategoryText('  ')).toBe('Uncategorized')
    expect(failureCategoryText('NEW_KIND')).toBe('New kind')
  })
})

describe('classificationSourceLabel and workflowTypeLabel', () => {
  it('who set a classification, in words', () => {
    expect(classificationSourceLabel('human')).toBe('set by a person')
    expect(classificationSourceLabel('analysis')).toBe('set by analysis')
    expect(classificationSourceLabel(null)).toBe('source unknown')
    expect(classificationSourceLabel('bulk_import')).toBe('bulk import')
  })

  it('the kind of pipeline run, in words', () => {
    expect(workflowTypeLabel('deep')).toBe('Deep investigation')
    expect(workflowTypeLabel('offline')).toBe('Standard analysis')
    expect(workflowTypeLabel('nightly_sweep')).toBe('Nightly sweep')
  })
})

describe('trailChoiceLabel', () => {
  it('a verdict reads in the shared words', () => {
    expect(trailChoiceLabel('GO')).toBe('Go')
    expect(trailChoiceLabel('NO_GO')).toBe('No-Go')
    expect(trailChoiceLabel('CONDITIONAL_GO')).toBe('Conditional')
  })

  it('every role reads as its label', () => {
    expect(ALL_ROLES.length).toBeGreaterThan(5)
    for (const role of ALL_ROLES) expect(trailChoiceLabel(role)).toBe(ROLE_INFO[role].label)
    expect(trailChoiceLabel('QA_LEAD')).toBe('QA Lead')
    expect(trailChoiceLabel('release_manager')).toBe('Release Manager')
  })

  it('an engine keeps its one name and a category its label', () => {
    for (const engine of Object.keys(ENGINE_NAME).filter((key) => key !== 'unknown')) {
      expect(trailChoiceLabel(engine)).toBe(ENGINE_NAME[engine])
    }
    expect(trailChoiceLabel('heuristic')).toBe('Rules-Based')
    expect(trailChoiceLabel('PRODUCT_BUG')).toBe('Product bug')
    expect(trailChoiceLabel('INFRASTRUCTURE')).toBe('Infrastructure')
  })

  it('a step\'s own word reads in sentence case; an outcome that is not an engine is not called one', () => {
    expect(trailChoiceLabel('skip_no_failures')).toBe('Skip no failures')
    expect(trailChoiceLabel('auto')).toBe('Auto')
    expect(trailChoiceLabel('unknown')).toBe('Unknown')
    expect(trailChoiceLabel('deduped:3')).toBe('Deduped: 3')
    expect(trailChoiceLabel('coverage:4/5')).toBe('Coverage: 4/5')
  })

  it('words, a number and an id are left as they are', () => {
    expect(trailChoiceLabel('Checkout total rounds the tax twice')).toBe('Checkout total rounds the tax twice')
    expect(trailChoiceLabel('12')).toBe('12')
    expect(trailChoiceLabel('3f2a1b4c-0000-4000-8000-00000000abcd')).toBe('3f2a1b4c-0000-4000-8000-00000000abcd')
    expect(trailChoiceLabel('')).toBe('—')
    expect(trailChoiceLabel(null)).toBe('—')
  })
})

describe('a stored comparison summary', () => {
  it('a sentence stored with the verdict as the database holds it reads in the shared words', () => {
    expect(verdictWordsIn('The AI verdict went from GO to NO_GO: one new suggested root cause.'))
      .toBe('The AI verdict went from Go to No-Go: one new suggested root cause.')
    expect(verdictWordsIn('Compared with the baseline run: verdict CONDITIONAL_GO (unchanged).'))
      .toBe('Compared with the baseline run: verdict Conditional (unchanged).')
  })

  it('a sentence already in words, and ordinary prose, is left as it came', () => {
    const written = 'Compared with the baseline run: verdict Go -> No-Go, 1 new root cause(s).'
    expect(verdictWordsIn(written)).toBe(written)
    expect(verdictWordsIn('Two login tests changed; go ahead once they pass.')).toBe('Two login tests changed; go ahead once they pass.')
    expect(verdictWordsIn(null)).toBe('')
  })

  it('the three stored shapes of an "analysis changes" line read in the labels', () => {
    expect(storedChangeLine('Baseline analysed by rules; current by llm. Category changes may reflect the engine, not the product.'))
      .toBe('Baseline analysed by Rules-Based; current by LLM (AI Agent). Category changes may reflect the engine, not the product.')
    expect(storedChangeLine('The analysis engine changed between these versions (ml -> none).'))
      .toBe('The analysis engine changed between these versions (Machine Learning -> no engine).')
    expect(storedChangeLine('Verdict GO -> NO_GO (risk 35 -> 72)')).toBe('Verdict Go -> No-Go (risk 35 -> 72)')
    expect(storedChangeLine('checkout total includes tax: INFRASTRUCTURE -> PRODUCT_BUG (confidence 60 -> 85)'))
      .toBe('checkout total includes tax: Infrastructure -> Product bug (confidence 60 -> 85)')
    expect(storedChangeLine('test_pay: none -> TEST_DATA (confidence n/a -> 70)'))
      .toBe('test_pay: none -> Test data (confidence n/a -> 70)')
  })

  it('a line the server already wrote in words is not reworded twice', () => {
    for (const line of [
      'Baseline analysed by Rules-Based; current by LLM (AI Agent). Category changes may reflect the engine, not the product.',
      'Verdict Go -> No-Go (risk 35 -> 72)',
      'checkout total includes tax: Infrastructure -> Product bug (confidence 60 -> 85)',
    ]) expect(storedChangeLine(line)).toBe(line)
  })

  it('a root cause or a test name a person wrote is printed as it came', () => {
    for (const line of [
      'New root cause: PRODUCT_BUG in checkout (4 tests)',
      'Resolved: rules engine timeout (6 tests)',
      'The analysis model changed between these versions (llama3.1 -> rules).',
      'test INFRASTRUCTURE -> PRODUCT_BUG migration: passes',
    ]) expect(storedChangeLine(line)).toBe(line)
  })

  it('the provenance banner reads the same whether the server wrote the stored engines or their names', () => {
    const shown = 'The analysis engine changed between these versions (Rules-Based → LLM (AI Agent)).'
    expect(engineWordsIn('The analysis engine changed between these versions (rules -> llm).', 'rules', 'llm')).toBe(shown)
    expect(engineWordsIn('The analysis engine changed between these versions (Rules-Based -> LLM (AI Agent)).', 'rules', 'llm')).toBe(shown)
    const cross = 'Baseline analysed by Rules-Based; current by LLM (AI Agent). Category changes may reflect the engine, not the product.'
    expect(engineWordsIn(cross, 'rules', 'llm')).toBe(cross)
  })
})
