/**
 * Issue 991: "AI analysis" names one thing, the result the analysis pipeline stored for a run (with a per-test
 * analysis for each analysed test result). The glossary says so, and the other things the phrase was once used
 * for keep their own names: the analysis pipeline (the work), the analysis mode (the setting) and an AI review
 * (scoring an authored test case). This test reads the sources as text and fails when one of the old uses returns.
 */
import { describe, expect, it } from 'vitest'
import concepts from '@/content/guide/concepts.md?raw'
import { FALLBACK_REASON_TEXT } from '@/components/releases/draftPhasesModel'

const SOURCES = {
  ...(import.meta.glob('/src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
  ...(import.meta.glob('/src/content/guide/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>),
}

/** An old use of the phrase, and the name that thing has. */
const OTHER_MEANINGS: Array<[RegExp, string]> = [
  [/AI analysis mode/i, 'analysis mode'],
  [/AI analysis pipeline/i, 'analysis pipeline'],
  [/triggers AI analysis/i, 'starts the analysis pipeline'],
  [/AI analysis to score/i, 'AI review'],
]

describe('"AI analysis" has one meaning', () => {
  it('the glossary defines it, and names the other things', () => {
    const entry = concepts.split('\n').find((line) => line.startsWith('**AI analysis**:')) ?? ''
    expect(entry).toContain('stored for one run')
    for (const name of ['per-test analysis', 'analysis pipeline', 'analysis mode', 'investigation', 'AI review']) {
      expect(entry).toContain(`**${name}**`)
    }
  })

  it('no source uses it for the pipeline, the setting or a test case review', () => {
    const found: string[] = []
    for (const [path, text] of Object.entries(SOURCES)) {
      if (/\.test\.tsx?$/.test(path)) continue
      for (const [pattern, name] of OTHER_MEANINGS) {
        if (pattern.test(text)) found.push(`${path}: ${pattern} (say "${name}")`)
      }
    }
    expect(found).toEqual([])
  })

  it('the draft badge names the setting as the settings page does', () => {
    expect(FALLBACK_REASON_TEXT.rules_mode).toBe('Analysis mode is set to Rules-Based')
  })
})
